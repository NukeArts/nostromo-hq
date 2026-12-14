  // Overview "Inspect All (N)" modal (TKT-0265).
  // Overview panels render only the top few rows inline (natural page flow, no inner
  // scrollers); the complete, searchable list lives in a scroll-contained modal.
  const OVERVIEW_INSPECT_INLINE_LIMIT = 4;

  const overviewInspectUi = {
    sources: Object.create(null),
    activeKey: null,
    backdrop: null,
    titleEl: null,
    countEl: null,
    searchEl: null,
    bodyEl: null,
    closeBtn: null,
    triggerEl: null,
    historyPushed: false,
    pendingBack: 0,
    listenersBound: false,
  };

  function overviewInspectOrderRunningFirst(items, isRunning) {
    // Stable partition: running items first, original (already ranked) order otherwise.
    const running = [];
    const rest = [];
    for (const item of items) {
      (isRunning(item) ? running : rest).push(item);
    }
    return running.concat(rest);
  }

  function createOverviewInspectFooter(total) {
    // Always reserves one muted line so crossing 4 -> 5 items never shifts panels below.
    const more = total > OVERVIEW_INSPECT_INLINE_LIMIT;
    const footer = el(
      "div",
      "oi-more-line",
      more ? `Showing ${OVERVIEW_INSPECT_INLINE_LIMIT} of ${total}` : ""
    );
    footer.setAttribute("data-oi-total", String(total));
    if (!more) {
      footer.setAttribute("aria-hidden", "true");
    }
    return footer;
  }

  function registerOverviewInspect(key, config) {
    overviewInspectUi.sources[key] = {
      key,
      title: config.title,
      buttonId: config.buttonId,
      emptyText: config.emptyText || "Nothing to show",
      items: [],
      button: null,
      disabled: false,
    };
    bindOverviewInspectButton(overviewInspectUi.sources[key]);
  }

  function bindOverviewInspectButton(source) {
    if (
      source.button ||
      typeof document === "undefined" ||
      typeof document.getElementById !== "function"
    ) {
      return;
    }
    const btn = document.getElementById(source.buttonId);
    if (!btn || typeof btn.addEventListener !== "function") {
      return;
    }
    source.button = btn;
    btn.addEventListener("click", () => openOverviewInspectModal(source.key, btn));
  }

  // Called by each panel on every render with the full ranked item list.
  // items: [{ search: string, build: () => Node }]
  function syncOverviewInspect(key, items, options = null) {
    const source = overviewInspectUi.sources[key];
    if (!source) {
      return;
    }
    bindOverviewInspectButton(source);
    source.items = Array.isArray(items) ? items : [];
    source.disabled = Boolean(options && options.disabled);
    const total = source.items.length;
    if (source.button) {
      const showButton = total > 0 || source.disabled;
      source.button.hidden = !showButton;
      source.button.textContent = `Inspect All (${total})`;
      source.button.disabled = source.disabled;
      source.button.setAttribute("aria-disabled", String(source.disabled));
    }
    if (overviewInspectUi.activeKey === key) {
      renderOverviewInspectList();
    }
  }

  function ensureOverviewInspectDom() {
    if (overviewInspectUi.backdrop) {
      return;
    }
    const backdrop = el("div", "project-modal-backdrop oi-backdrop hidden");
    backdrop.setAttribute("data-overview-inspect", "true");
    const dialog = el("div", "oi-modal");
    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "true");
    dialog.setAttribute("aria-labelledby", "overview-inspect-title");

    const header = el("div", "oi-header");
    const titleWrap = el("div", "oi-title-wrap");
    const title = el("h2", "oi-title", "");
    title.id = "overview-inspect-title";
    const count = el("span", "oi-count mono", "");
    titleWrap.appendChild(title);
    titleWrap.appendChild(count);
    const search = document.createElement("input");
    search.type = "search";
    search.className = "oi-search";
    search.placeholder = "Search…";
    search.setAttribute("aria-label", "Filter items");
    search.autocomplete = "off";
    const close = el("button", "btn btn-secondary oi-close", "Close");
    close.type = "button";
    close.setAttribute("aria-label", "Close");
    header.appendChild(titleWrap);
    header.appendChild(search);
    header.appendChild(close);

    const body = el("div", "oi-body");
    body.setAttribute("role", "list");
    dialog.appendChild(header);
    dialog.appendChild(body);
    backdrop.appendChild(dialog);
    document.body.appendChild(backdrop);

    overviewInspectUi.backdrop = backdrop;
    overviewInspectUi.titleEl = title;
    overviewInspectUi.countEl = count;
    overviewInspectUi.searchEl = search;
    overviewInspectUi.bodyEl = body;
    overviewInspectUi.closeBtn = close;

    search.addEventListener("input", () => renderOverviewInspectList());
    close.addEventListener("click", () => closeOverviewInspectModal({ restoreFocus: true }));
    backdrop.addEventListener("mousedown", (event) => {
      if (event.target === backdrop) {
        closeOverviewInspectModal({ restoreFocus: true });
      }
    });
    if (!overviewInspectUi.listenersBound) {
      overviewInspectUi.listenersBound = true;
      document.addEventListener("keydown", handleOverviewInspectKeydown, true);
      window.addEventListener("popstate", handleOverviewInspectPopstate);
    }
  }

  function renderOverviewInspectList() {
    const ui = overviewInspectUi;
    const source = ui.activeKey ? ui.sources[ui.activeKey] : null;
    if (!source || !ui.bodyEl) {
      return;
    }
    const query = String(ui.searchEl.value || "").trim();
    const needle = query.toLowerCase();
    const total = source.items.length;
    const matched = needle
      ? source.items.filter((item) => String(item.search || "").toLowerCase().includes(needle))
      : source.items;
    const prevScroll = ui.bodyEl.scrollTop;

    ui.titleEl.textContent = source.title;
    ui.countEl.textContent = needle ? `${matched.length} of ${total}` : String(total);

    const nodes = [];
    if (total === 0) {
      nodes.push(el("div", "oi-empty", source.emptyText));
    } else if (matched.length === 0) {
      const empty = el("div", "oi-empty", `No matches for '${query}' `);
      const clear = el("button", "oi-clear-link", "Clear");
      clear.type = "button";
      clear.addEventListener("click", () => {
        ui.searchEl.value = "";
        renderOverviewInspectList();
        ui.searchEl.focus();
      });
      empty.appendChild(clear);
      nodes.push(empty);
    } else {
      for (const item of matched) {
        const row = el("div", "oi-row");
        row.setAttribute("role", "listitem");
        row.appendChild(item.build());
        nodes.push(row);
      }
    }
    replaceNodeChildren(ui.bodyEl, ...nodes);
    ui.bodyEl.scrollTop = prevScroll;
  }

  function openOverviewInspectModal(key, triggerEl) {
    const source = overviewInspectUi.sources[key];
    if (!source || source.disabled || overviewInspectUi.activeKey) {
      return;
    }
    ensureOverviewInspectDom();
    const ui = overviewInspectUi;
    ui.activeKey = key;
    ui.triggerEl = triggerEl || source.button || null;
    ui.searchEl.value = "";
    ui.bodyEl.scrollTop = 0;
    state.overviewInspectModalOpen = true;
    renderOverviewInspectList();
    ui.backdrop.classList.remove("hidden");
    if (typeof syncModalBodyScrollLock === "function") {
      syncModalBodyScrollLock();
    }
    try {
      history.pushState({ __hqOverviewInspect: true }, "");
      ui.historyPushed = true;
    } catch (_err) {
      ui.historyPushed = false;
    }
    ui.searchEl.focus();
  }

  function closeOverviewInspectModal(options = null, fromPopstate = false) {
    const ui = overviewInspectUi;
    if (!ui.activeKey) {
      return;
    }
    ui.activeKey = null;
    state.overviewInspectModalOpen = false;
    if (ui.backdrop) {
      ui.backdrop.classList.add("hidden");
    }
    if (typeof syncModalBodyScrollLock === "function") {
      syncModalBodyScrollLock();
    }
    if (ui.historyPushed && !fromPopstate) {
      ui.historyPushed = false;
      try {
        ui.pendingBack += 1;
        history.back();
      } catch (_err) {
        /* ignore */
      }
    }
    ui.historyPushed = false;
    const trigger = ui.triggerEl;
    ui.triggerEl = null;
    if ((!options || options.restoreFocus !== false) && trigger && trigger.isConnected) {
      if (!trigger.hidden && typeof trigger.focus === "function") {
        trigger.focus();
      }
    }
  }

  function handleOverviewInspectPopstate() {
    if (overviewInspectUi.pendingBack > 0) {
      overviewInspectUi.pendingBack -= 1;
      return;
    }
    if (overviewInspectUi.activeKey) {
      overviewInspectUi.historyPushed = false;
      closeOverviewInspectModal({ restoreFocus: true }, true);
    }
  }

  function handleOverviewInspectKeydown(event) {
    const ui = overviewInspectUi;
    if (!ui.activeKey) {
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      closeOverviewInspectModal({ restoreFocus: true });
      return;
    }
    if (event.key !== "Tab") {
      return;
    }
    const focusables = Array.from(
      ui.backdrop.querySelectorAll("button, input, [href], [tabindex]:not([tabindex='-1'])")
    ).filter((node) => !node.disabled && !node.hidden);
    if (focusables.length === 0) {
      return;
    }
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    const active = document.activeElement;
    if (event.shiftKey && (active === first || !ui.backdrop.contains(active))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && (active === last || !ui.backdrop.contains(active))) {
      event.preventDefault();
      first.focus();
    }
  }

  registerOverviewInspect("workloads", {
    title: "Active Agent Workloads",
    buttonId: "workloads-inspect-btn",
    emptyText: "No workloads",
  });
  registerOverviewInspect("containers", {
    title: "Containers (Podman)",
    buttonId: "containers-inspect-btn",
    emptyText: "No containers",
  });
