  /* Design Studio Phase 3: Fleet Design Re-Run Modal (TKT-0338) */
  const dfrUi = {
    open: false, loading: false, submitting: false, overnight: false, requestSeq: 0,
    candidates: [], selected: new Set(), results: null, carryContext: null,
    alertText: "", triggerEl: null, historyPushed: false, domReady: false,
  };

  function _dfrNode(tag, cls, text = "", attrs = null, kids = null) {
    const node = el(tag, cls, text);
    if (tag === "button") node.type = "button";
    if (attrs) for (const [k, v] of Object.entries(attrs)) if (k === "id") node.id = v; else node.setAttribute(k, v);
    if (kids) for (const k of kids) if (k) node.appendChild(k);
    return node;
  }

  function _dfrHumanize(slug) {
    return String(slug || "").trim().split(/[-_]+/).filter(Boolean)
      .map((p) => p.charAt(0).toUpperCase() + p.slice(1)).join(" ");
  }

  function _dfrShortSkip(reason) {
    const text = String(reason || "").trim();
    const low = text.toLowerCase();
    if (low.includes("protected")) return "Protected control-plane";
    if (low.includes("cli") || low.includes("backend") || low.includes("no user-facing")) return "CLI / Backend only";
    return text || "Ineligible repository";
  }

  function _dfrTicketHref(key) {
    const base = typeof buildTicketsBaseUrl === "function" ? buildTicketsBaseUrl() : "";
    const theme = state && state.theme === "light" ? "light" : "dark";
    const size = state && state.textSize === "large" ? "large" : "normal";
    const cleaned = String(key || "").trim();
    const q = `?theme=${encodeURIComponent(theme)}&textSize=${encodeURIComponent(size)}`;
    return cleaned ? `${base}/${q}#${encodeURIComponent(cleaned)}` : `${base}/${q}`;
  }

  function _dfrCarryFromDesignStudio() {
    const ds = state && state.designStudio;
    if (!ds) return null;
    const isCustom = ds.modeChoice === "custom";
    const defaultTheme = (isCustom ? ds.customDefaultTheme : ds.modeChoice === "pragmatic-light" ? "light" : "dark") === "light" ? "light" : "dark";
    const axes = typeof buildDesignBreakoutPayloadFields === "function"
      ? buildDesignBreakoutPayloadFields(ds)
      : { archetype: ds.archetype || ds.mood || "obsidian-instrument", boldness: ds.boldness || "distinctive" };
    const editVal = isCustom
      ? ((els && els.dsBrandEditTextarea && ds.brandViewMode === "edit" ? els.dsBrandEditTextarea.value : ds.brandMarkdown)
        || (ds.proposal && ds.proposal.brand_markdown) || "") : "";
    return {
      sourceProject: ds.project || "", archetype: axes.archetype || "", boldness: axes.boldness || "distinctive",
      default_theme: defaultTheme, layout_rhythm: axes.layout_rhythm || "", composition: axes.composition || "",
      surface_material: axes.surface_material || "", typography_voice: axes.typography_voice || "",
      brandMarkdown: String(editVal).trim(),
    };
  }

  function _dfrEnsureDom() {
    if (dfrUi.domReady || typeof document === "undefined" || !document.body) return;
    const countEl = _dfrNode("span", "dfr-count mono", "0 of 0 eligible selected", { id: "dfr-selection-count" });
    const closeBtn = _dfrNode("button", "btn-secondary dfr-close-btn", "×", { id: "dfr-close-btn", "aria-label": "Close Fleet Design Re-Run" });
    const header = _dfrNode("header", "dfr-header", "", null, [
      _dfrNode("div", "dfr-header-left", "", null, [_dfrNode("h2", "dfr-title", "Fleet Design Re-Run", { id: "dfr-title" }), countEl]), closeBtn,
    ]);
    const contextBanner = _dfrNode("div", "dfr-context-banner hidden", "", { id: "dfr-context-banner" });
    const alertTextEl = _dfrNode("span", "dfr-alert-text", "");
    const alertDismiss = _dfrNode("button", "dfr-alert-dismiss", "×", { "aria-label": "Dismiss error" });
    const alertEl = _dfrNode("div", "dfr-alert hidden", "", { id: "dfr-alert", role: "alert" }, [alertTextEl, alertDismiss]);
    const modeAutopilotBtn = _dfrNode("button", "dfr-segment-btn is-active", "Run Now via Autopilot", { role: "radio", "aria-checked": "true", "data-dfr-overnight": "false" });
    const modeOvernightBtn = _dfrNode("button", "dfr-segment-btn", "Queue in Overnight Pool", { role: "radio", "aria-checked": "false", "data-dfr-overnight": "true" });
    const selectAllBtn = _dfrNode("button", "dfr-link-btn", "Select All");
    const clearBtn = _dfrNode("button", "dfr-link-btn", "Clear");
    const controlsEl = _dfrNode("div", "dfr-controls", "", null, [
      _dfrNode("div", "dfr-segment-track", "", { role: "radiogroup", "aria-label": "Dispatch Mode" }, [modeAutopilotBtn, modeOvernightBtn]),
      _dfrNode("div", "dfr-select-actions", "", null, [selectAllBtn, clearBtn]),
    ]);
    const bodyEl = _dfrNode("div", "dfr-body", "", { id: "dfr-body" });
    const backBtn = _dfrNode("button", "btn-secondary hidden", "← Back to Selection");
    const cancelBtn = _dfrNode("button", "btn-secondary", "Cancel");
    const submitBtn = _dfrNode("button", "dfr-primary-btn", "Apply & Queue Restyle Tickets", { id: "dfr-submit-btn" });
    const footer = _dfrNode("footer", "dfr-footer", "", null, [
      _dfrNode("div", "dfr-footer-left", "", null, [backBtn]), _dfrNode("div", "dfr-footer-right", "", null, [cancelBtn, submitBtn]),
    ]);
    const dialog = _dfrNode("div", "dfr-modal", "", { id: "dfr-modal", role: "dialog", "aria-modal": "true", "aria-labelledby": "dfr-title", tabindex: "-1" },
      [header, contextBanner, alertEl, controlsEl, bodyEl, footer]);
    const backdrop = _dfrNode("div", "dfr-backdrop hidden", "", { id: "dfr-backdrop", "aria-hidden": "true" }, [dialog]);
    document.body.appendChild(backdrop);

    Object.assign(dfrUi, {
      domReady: true, backdrop, dialog, countEl, closeBtn, contextBanner, alertEl, alertTextEl,
      controlsEl, modeAutopilotBtn, modeOvernightBtn, selectAllBtn, clearBtn, bodyEl, backBtn, cancelBtn, submitBtn,
    });

    const closeNow = () => closeDesignFleetRerunModal({ restoreFocus: true });
    closeBtn.addEventListener("click", closeNow);
    cancelBtn.addEventListener("click", closeNow);
    backdrop.addEventListener("click", (ev) => { if (ev && ev.target === backdrop) closeNow(); });
    alertDismiss.addEventListener("click", () => { dfrUi.alertText = ""; renderDesignFleetRerunModal(); });
    modeAutopilotBtn.addEventListener("click", () => { if (!dfrUi.submitting) { dfrUi.overnight = false; renderDesignFleetRerunModal(); } });
    modeOvernightBtn.addEventListener("click", () => { if (!dfrUi.submitting) { dfrUi.overnight = true; renderDesignFleetRerunModal(); } });
    selectAllBtn.addEventListener("click", () => {
      if (dfrUi.submitting) return;
      for (const c of dfrUi.candidates) if (c && c.eligible) dfrUi.selected.add(c.project);
      renderDesignFleetRerunModal();
    });
    clearBtn.addEventListener("click", () => { if (!dfrUi.submitting) { dfrUi.selected.clear(); renderDesignFleetRerunModal(); } });
    backBtn.addEventListener("click", () => { dfrUi.results = null; dfrUi.alertText = ""; renderDesignFleetRerunModal(); });
    submitBtn.addEventListener("click", () => void submitDesignFleetRerun());
  }

  function trapDesignFleetRerunFocus(event) {
    if (dfrUi.open && typeof trapModalTabFocus === "function") {
      trapModalTabFocus(dfrUi.dialog, event, { fallbackEl: dfrUi.closeBtn });
    }
  }

  function _dfrBuildRow(cand, eligible) {
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.className = "dfr-checkbox";
    cb.checked = eligible ? dfrUi.selected.has(cand.project) : false;
    cb.disabled = !eligible || dfrUi.submitting;
    if (!eligible) cb.setAttribute("aria-disabled", "true");
    cb.setAttribute("data-dfr-project", cand.project);
    if (eligible) cb.addEventListener("change", () => { if (cb.checked) dfrUi.selected.add(cand.project); else dfrUi.selected.delete(cand.project); renderDesignFleetRerunModal(); });
    const label = _dfrNode("label", "dfr-row-label", "", null, [cb, _dfrNode("span", "dfr-repo-name mono", cand.project)]);
    if (eligible) {
      const modeText = typeof formatDesignModeLabel === "function"
        ? formatDesignModeLabel(cand.current_mode, cand.current_default_theme)
        : `${_dfrHumanize(cand.current_mode || "pragmatic")} · ${_dfrHumanize(cand.current_default_theme || "dark")}`;
      const modeChip = _dfrNode("span", "dfr-chip", modeText);
      const signals = Array.isArray(cand.ui_signals) ? cand.ui_signals : [];
      if (signals.length > 0 && typeof setCustomTooltip === "function") setCustomTooltip(modeChip, `Detected UI signals: ${signals.slice(0, 5).join(", ")}`);
      const archSlug = (dfrUi.carryContext && dfrUi.carryContext.archetype) || cand.recommended_archetype || "";
      label.appendChild(_dfrNode("span", "dfr-row-chips", "", null, [modeChip, archSlug ? _dfrNode("span", "dfr-chip is-arch", _dfrHumanize(archSlug)) : null]));
    } else {
      const reasonEl = _dfrNode("span", "dfr-reason", _dfrShortSkip(cand.skip_reason));
      if (cand.skip_reason && typeof setCustomTooltip === "function") setCustomTooltip(reasonEl, cand.skip_reason);
      label.appendChild(reasonEl);
    }
    return _dfrNode("li", eligible ? "dfr-row" : "dfr-row is-disabled", "", null, [label]);
  }

  function _dfrRenderChecklist() {
    if (dfrUi.candidates.length === 0) {
      dfrUi.bodyEl.appendChild(_dfrNode("div", "dfr-empty", "No workspace repositories found."));
      return;
    }
    const eligible = dfrUi.candidates.filter((c) => c && c.eligible);
    const ineligible = dfrUi.candidates.filter((c) => c && !c.eligible);
    dfrUi.bodyEl.appendChild(_dfrNode("ul", "dfr-list", "", null, eligible.map((c) => _dfrBuildRow(c, true))));
    if (ineligible.length > 0) {
      dfrUi.bodyEl.appendChild(_dfrNode("div", "dfr-divider", `Skipped / Ineligible (${ineligible.length})`));
      dfrUi.bodyEl.appendChild(_dfrNode("ul", "dfr-list", "", null, ineligible.map((c) => _dfrBuildRow(c, false))));
    }
  }

  function _dfrRenderResults() {
    const res = dfrUi.results || {};
    dfrUi.bodyEl.appendChild(_dfrNode("div", "dfr-summary-strip", "", null, [
      ["Updated", Number(res.updated_count) || 0], ["Queued", Number(res.tickets_created) || 0],
      ["Deduped", Number(res.tickets_deduplicated) || 0], ["Skipped", Number(res.skipped_count) || 0],
      ["Errors", Number(res.error_count) || 0],
    ].map(([label, val]) => _dfrNode("span", "dfr-summary-pill mono", `${label}: ${val}`))));

    const items = Array.isArray(res.results) ? res.results : [];
    if (items.length === 0) {
      dfrUi.bodyEl.appendChild(_dfrNode("div", "dfr-empty", "No projects were processed."));
      return;
    }
    const rows = [];
    for (const item of items) {
      if (!item || typeof item !== "object") continue;
      const st = String(item.status || "updated").toLowerCase();
      const cls = st === "queued" || st === "updated" ? "is-ok" : st === "error" ? "is-danger" : "is-warn";
      const tktKey = item.ticket_id || item.existing_ticket_id || "";
      let link = null;
      if (tktKey) {
        link = _dfrNode("a", "dfr-ticket-link mono", tktKey, {
          href: _dfrTicketHref(tktKey), target: "_blank", rel: "noopener noreferrer",
        });
        link.addEventListener("click", (ev) => {
          if (typeof openTicketInTracker === "function") { if (ev && ev.preventDefault) ev.preventDefault(); openTicketInTracker(tktKey, { newTab: true }); }
        });
      }
      rows.push(_dfrNode("li", "dfr-result-row", "", null, [
        _dfrNode("span", "dfr-repo-name mono", item.project || "unknown"),
        _dfrNode("span", `dfr-chip ${cls}`, item.existing_ticket_id && st === "updated" ? "Deduped" : _dfrHumanize(st)),
        link,
        typeof item.reason === "string" && item.reason.trim() ? _dfrNode("span", "dfr-reason", item.reason.trim()) : null,
      ]));
    }
    dfrUi.bodyEl.appendChild(_dfrNode("ul", "dfr-list", "", null, rows));
  }

  function renderDesignFleetRerunModal() {
    if (!dfrUi.domReady) return;
    const eligible = dfrUi.candidates.filter((c) => c && c.eligible);
    const selectedCount = eligible.filter((c) => dfrUi.selected.has(c.project)).length;
    const inResults = Boolean(dfrUi.results);
    dfrUi.countEl.textContent = inResults
      ? `${(dfrUi.results.results || []).length} processed`
      : `${selectedCount} of ${eligible.length} eligible selected`;

    if (dfrUi.carryContext) {
      const ctx = dfrUi.carryContext;
      const parts = [_dfrHumanize(ctx.archetype), _dfrHumanize(ctx.boldness), _dfrHumanize(ctx.default_theme), ctx.brandMarkdown ? "Custom BRAND.md" : ""].filter(Boolean);
      dfrUi.contextBanner.textContent = `Carrying${ctx.sourceProject ? ` from ${ctx.sourceProject}` : ""}: ${parts.join(" · ")}`;
      dfrUi.contextBanner.classList.remove("hidden");
    } else {
      dfrUi.contextBanner.classList.add("hidden");
    }

    dfrUi.alertTextEl.textContent = dfrUi.alertText || "";
    dfrUi.alertEl.classList.toggle("hidden", !dfrUi.alertText);
    dfrUi.controlsEl.classList.toggle("hidden", inResults);
    dfrUi.modeAutopilotBtn.classList.toggle("is-active", !dfrUi.overnight);
    dfrUi.modeAutopilotBtn.setAttribute("aria-checked", String(!dfrUi.overnight));
    dfrUi.modeOvernightBtn.classList.toggle("is-active", dfrUi.overnight);
    dfrUi.modeOvernightBtn.setAttribute("aria-checked", String(dfrUi.overnight));
    dfrUi.selectAllBtn.disabled = dfrUi.loading || dfrUi.submitting || eligible.length === 0;
    dfrUi.clearBtn.disabled = dfrUi.loading || dfrUi.submitting || selectedCount === 0;

    clearNode(dfrUi.bodyEl);
    if (dfrUi.loading) dfrUi.bodyEl.appendChild(_dfrNode("div", "dfr-empty", "Scanning workspace repositories…"));
    else if (inResults) _dfrRenderResults();
    else _dfrRenderChecklist();

    dfrUi.backBtn.classList.toggle("hidden", !inResults);
    dfrUi.cancelBtn.textContent = inResults ? "Close" : "Cancel";
    dfrUi.submitBtn.classList.toggle("hidden", inResults);
    dfrUi.submitBtn.disabled = dfrUi.loading || dfrUi.submitting || selectedCount === 0;
    dfrUi.submitBtn.textContent = dfrUi.submitting ? "Applying…" : "Apply & Queue Restyle Tickets";
  }

  async function _dfrReadError(resp, fallback) {
    try { const err = await resp.json(); if (err && err.detail) return String(err.detail); } catch (_e) {}
    return `${fallback} (HTTP ${resp.status})`;
  }

  async function _dfrFetchCandidates(reqSeq) {
    try {
      const resp = await fetch("/api/design/fleet-candidates", { headers: { Accept: "application/json" }, cache: "no-store" });
      if (!resp.ok) throw new Error(await _dfrReadError(resp, "Failed to load candidates"));
      const data = await resp.json();
      if (reqSeq !== dfrUi.requestSeq || !dfrUi.open) return;
      dfrUi.loading = false;
      dfrUi.candidates = Array.isArray(data && data.candidates) ? data.candidates : [];
      dfrUi.selected = new Set(dfrUi.candidates.filter((c) => c && c.eligible).map((c) => c.project));
    } catch (err) {
      if (reqSeq !== dfrUi.requestSeq || !dfrUi.open) return;
      dfrUi.loading = false;
      dfrUi.alertText = err instanceof Error ? err.message : "Failed to load workspace candidates.";
    }
    renderDesignFleetRerunModal();
  }

  async function submitDesignFleetRerun() {
    if (!dfrUi.open || dfrUi.submitting || dfrUi.loading) return;
    const eligibleSet = new Set(dfrUi.candidates.filter((c) => c && c.eligible).map((c) => c.project));
    const projects = Array.from(dfrUi.selected).filter((name) => eligibleSet.has(name));
    if (projects.length === 0) return;
    const reqSeq = dfrUi.requestSeq;
    dfrUi.submitting = true;
    dfrUi.alertText = "";
    renderDesignFleetRerunModal();

    const payload = { projects, create_tickets: true, overnight: Boolean(dfrUi.overnight) };
    const ctx = dfrUi.carryContext;
    if (ctx) {
      for (const k of ["archetype", "boldness", "default_theme", "layout_rhythm", "composition", "surface_material", "typography_voice"]) {
        if (ctx[k]) payload[k] = ctx[k];
      }
      if (ctx.brandMarkdown) payload.overrides = projects.map((project) => ({ project, brand_markdown: ctx.brandMarkdown }));
    }
    try {
      const resp = await fetch("/api/design/fleet-rerun", {
        method: "POST", headers: { "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify(payload),
      });
      if (!resp.ok) throw new Error(await _dfrReadError(resp, "Fleet re-run failed"));
      const data = await resp.json();
      if (reqSeq !== dfrUi.requestSeq || !dfrUi.open) return;
      dfrUi.submitting = false;
      dfrUi.results = data && typeof data === "object" ? data : { results: [] };
    } catch (err) {
      if (reqSeq !== dfrUi.requestSeq || !dfrUi.open) return;
      dfrUi.submitting = false;
      dfrUi.alertText = err instanceof Error ? err.message : "Fleet re-run request failed.";
    }
    renderDesignFleetRerunModal();
  }

  function openDesignFleetRerunModal({ carryContext = null, triggerEl = null, reuseHistoryEntry = false } = {}) {
    _dfrEnsureDom();
    if (!dfrUi.backdrop) return;
    if (typeof hideDarkTooltip === "function") hideDarkTooltip();
    Object.assign(dfrUi, {
      open: true, loading: true, submitting: false, overnight: false, results: null, alertText: "",
      candidates: [], selected: new Set(), carryContext: carryContext || null,
      triggerEl: triggerEl || (typeof document !== "undefined" ? document.activeElement : null),
    });
    if (state) state.designFleetRerunOpen = true;
    const reqSeq = (dfrUi.requestSeq += 1);
    if (!dfrUi.historyPushed && reuseHistoryEntry) {
      const hist = typeof window !== "undefined" ? window.history : null;
      if (hist && typeof hist.replaceState === "function") {
        const next = hist.state && typeof hist.state === "object" ? { ...hist.state } : {};
        delete next.__hqDesignStudioModal;
        try { hist.replaceState({ ...next, __hqDesignFleetRerunModal: true }, ""); } catch (_e) {}
      }
      dfrUi.historyPushed = true;
    } else if (!dfrUi.historyPushed && typeof pushModalHistoryEntry === "function") {
      dfrUi.historyPushed = pushModalHistoryEntry("__hqDesignFleetRerunModal");
    }
    dfrUi.backdrop.classList.remove("hidden");
    dfrUi.backdrop.setAttribute("aria-hidden", "false");
    if (typeof syncModalBodyScrollLock === "function") syncModalBodyScrollLock();
    renderDesignFleetRerunModal();
    if (dfrUi.closeBtn && typeof dfrUi.closeBtn.focus === "function") dfrUi.closeBtn.focus();
    void _dfrFetchCandidates(reqSeq);
  }

  function closeDesignFleetRerunModal({ restoreFocus = true, fromPopstate = false } = {}) {
    if (!dfrUi.open) return;
    const prevTrigger = dfrUi.triggerEl;
    Object.assign(dfrUi, { open: false, loading: false, submitting: false, triggerEl: null });
    if (state) state.designFleetRerunOpen = false;
    dfrUi.requestSeq += 1;
    if (dfrUi.historyPushed) {
      dfrUi.historyPushed = false;
      if (typeof popModalHistoryEntry === "function") popModalHistoryEntry("__hqDesignFleetRerunModal", { fromPopstate });
    }
    if (typeof hideDarkTooltip === "function") hideDarkTooltip();
    if (dfrUi.backdrop) { dfrUi.backdrop.classList.add("hidden"); dfrUi.backdrop.setAttribute("aria-hidden", "true"); }
    if (typeof syncModalBodyScrollLock === "function") syncModalBodyScrollLock();
    if (restoreFocus && prevTrigger && prevTrigger.isConnected !== false && typeof prevTrigger.focus === "function") prevTrigger.focus();
  }

  function bindDesignFleetRerunEvents() {
    if (typeof document === "undefined" || typeof document.getElementById !== "function") return;
    const wsBtn = document.getElementById("workspace-fleet-rerun-btn");
    if (wsBtn && wsBtn.addEventListener) wsBtn.addEventListener("click", () => openDesignFleetRerunModal({ carryContext: null, triggerEl: wsBtn }));
    const dsBtn = document.getElementById("ds-footer-fleet-rerun-btn");
    if (dsBtn && dsBtn.addEventListener) dsBtn.addEventListener("click", () => {
      const ds = state && state.designStudio;
      const reuseHistoryEntry = Boolean(ds && ds.historyPushed);
      const carryContext = _dfrCarryFromDesignStudio();
      if (typeof closeDesignStudioModal === "function") closeDesignStudioModal({ restoreFocus: false, fromPopstate: reuseHistoryEntry });
      openDesignFleetRerunModal({ carryContext, triggerEl: (ds && ds.triggerEl) || dsBtn, reuseHistoryEntry });
    });
  }
