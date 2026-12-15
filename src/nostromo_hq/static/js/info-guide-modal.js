  const infoGuideUi = {
    open: false,
    loading: false,
    error: null,
    activeTab: "tldr",
    category: "all",
    search: "",
    data: null,
    selectedSheetId: null,
    sheetCacheById: {},
    sheetLoadingId: null,
    sheetError: null,
    indexRequestSeq: 0,
    sheetRequestSeq: 0,
    mobileView: "list",
    mobileReaderHistoryPushed: false,
    triggerEl: null,
  };

  function getInfoGuideDom() {
    return {
      openBtn: document.getElementById("header-info-guide-btn"),
      backdrop: document.getElementById("info-guide-backdrop"),
      modal: document.getElementById("info-guide-modal"),
      closeBtn: document.getElementById("ig-modal-close"),
      metaEl: document.getElementById("ig-modal-meta"),
      errorBanner: document.getElementById("ig-modal-error"),
      tabSwitch: document.getElementById("ig-tab-switch"),
      tabTldr: document.getElementById("ig-tab-tldr"),
      tabSheets: document.getElementById("ig-tab-sheets"),
      panelTldr: document.getElementById("ig-panel-tldr"),
      panelSheets: document.getElementById("ig-panel-sheets"),
      tldrGrid: document.getElementById("ig-tldr-grid"),
      archSection: document.getElementById("ig-arch-section"),
      archCount: document.getElementById("ig-arch-count"),
      archGrid: document.getElementById("ig-arch-grid"),
      categoryFilters: document.getElementById("ig-category-filters"),
      searchInput: document.getElementById("ig-sheets-search"),
      searchClearBtn: document.getElementById("ig-search-clear-btn"),
      sheetsList: document.getElementById("ig-sheets-list"),
      mobileBackBtn: document.getElementById("ig-mobile-back-btn"),
      readerHeader: document.getElementById("ig-reader-header"),
      readerTitle: document.getElementById("ig-reader-title"),
      readerCategory: document.getElementById("ig-reader-category"),
      readerMeta: document.getElementById("ig-reader-meta"),
      readerContent: document.getElementById("ig-reader-content"),
      readerPane: document.getElementById("ig-sheets-reader-pane"),
    };
  }

  function isInfoGuideMobileViewport() {
    return typeof window !== "undefined" && (Number(window.innerWidth) || 0) <= 760;
  }

  function formatInfoGuideCategoryLabel(category) {
    if (category === "playbook") return "Playbook";
    if (category === "roles") return "Roles";
    if (category === "projects") return "Projects";
    return category ? String(category) : "Guide";
  }

  function formatInfoGuideDate(rawIso) {
    if (!rawIso || typeof rawIso !== "string") return "";
    const parsed = new Date(rawIso.trim());
    if (Number.isNaN(parsed.getTime())) return "";
    const p2 = (v) => String(v).padStart(2, "0");
    return `${parsed.getFullYear()}-${p2(parsed.getMonth() + 1)}-${p2(parsed.getDate())} ${p2(parsed.getHours())}:${p2(parsed.getMinutes())}`;
  }

  function formatInfoGuideBytes(bytes) {
    const n = Number(bytes);
    if (!Number.isFinite(n) || n <= 0) return "";
    if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${Math.round(n)} B`;
  }

  function syncInfoGuideMobileViewAttr(dom) {
    if (!dom.panelSheets) return;
    const view = infoGuideUi.mobileView === "reader" ? "reader" : "list";
    if (dom.panelSheets.dataset) dom.panelSheets.dataset.igMobileView = view;
    if (typeof dom.panelSheets.setAttribute === "function") {
      dom.panelSheets.setAttribute("data-ig-mobile-view", view);
    }
  }

  function setInfoGuideMobileView(nextView, { pushHistory = false, fromPopstate = false } = {}) {
    const dom = getInfoGuideDom();
    const target = nextView === "reader" ? "reader" : "list";
    const prev = infoGuideUi.mobileView;
    infoGuideUi.mobileView = target;
    syncInfoGuideMobileViewAttr(dom);

    if (
      target === "reader" &&
      prev !== "reader" &&
      pushHistory &&
      isInfoGuideMobileViewport() &&
      !infoGuideUi.mobileReaderHistoryPushed
    ) {
      infoGuideUi.mobileReaderHistoryPushed = pushModalHistoryEntry("__hqInfoGuideMobileReader");
    } else if (target === "list" && prev === "reader") {
      if (fromPopstate) {
        infoGuideUi.mobileReaderHistoryPushed = false;
      } else if (infoGuideUi.mobileReaderHistoryPushed) {
        infoGuideUi.mobileReaderHistoryPushed = false;
        popModalHistoryEntry("__hqInfoGuideMobileReader", { fromPopstate: false });
      }
    }
  }

  function getFilteredInfoSheets() {
    const sheets = infoGuideUi.data && Array.isArray(infoGuideUi.data.sheets) ? infoGuideUi.data.sheets : [];
    const cat = infoGuideUi.category || "all";
    const query = String(infoGuideUi.search || "").trim().toLowerCase();
    return sheets.filter((sheet) => {
      if (!sheet) return false;
      if (cat !== "all" && sheet.category !== cat) return false;
      if (!query) return true;
      const haystack = `${sheet.title || ""} ${sheet.tldr || ""} ${sheet.source_label || ""} ${sheet.category || ""}`.toLowerCase();
      return haystack.includes(query);
    });
  }

  function renderInfoGuideHeaderMeta(dom) {
    if (!dom.metaEl) return;
    if (infoGuideUi.loading && !infoGuideUi.data) {
      dom.metaEl.textContent = "Loading…";
      return;
    }
    const data = infoGuideUi.data;
    if (!data) {
      dom.metaEl.textContent = "Quick reference";
      return;
    }
    const cardCount = Array.isArray(data.tldr_cards) ? data.tldr_cards.length : 0;
    const sheetCount = Array.isArray(data.sheets) ? data.sheets.length : 0;
    const archCount = Array.isArray(data.architecture_sheets) ? data.architecture_sheets.length : 0;
    if (infoGuideUi.activeTab === "tldr") {
      dom.metaEl.textContent = `${cardCount} quick cards · ${sheetCount} live sheets`;
    } else {
      const archPart = archCount > 0 ? `${archCount} A4 · ` : "";
      dom.metaEl.textContent = `${archPart}${sheetCount} Markdown sheets`;
    }
  }

  function renderInfoGuideTabs(dom) {
    const isTldr = infoGuideUi.activeTab !== "sheets";
    if (dom.tabTldr) {
      dom.tabTldr.classList.toggle("is-active", isTldr);
      dom.tabTldr.setAttribute("aria-pressed", isTldr ? "true" : "false");
    }
    if (dom.tabSheets) {
      dom.tabSheets.classList.toggle("is-active", !isTldr);
      dom.tabSheets.setAttribute("aria-pressed", !isTldr ? "true" : "false");
    }
    if (dom.panelTldr) {
      dom.panelTldr.classList.toggle("hidden", !isTldr);
    }
    if (dom.panelSheets) {
      dom.panelSheets.classList.toggle("hidden", isTldr);
    }
    syncInfoGuideMobileViewAttr(dom);
    renderInfoGuideHeaderMeta(dom);
  }

  function renderInfoGuideTldrCards(dom) {
    if (!dom.tldrGrid) return;
    clearNode(dom.tldrGrid);

    if (infoGuideUi.loading && !infoGuideUi.data) {
      dom.tldrGrid.appendChild(el("div", "ig-empty-state", "Loading Nostromo Guide…"));
      return;
    }
    const cards = infoGuideUi.data && Array.isArray(infoGuideUi.data.tldr_cards)
      ? infoGuideUi.data.tldr_cards
      : [];
    if (cards.length === 0) {
      dom.tldrGrid.appendChild(el("div", "ig-empty-state", "No Quick TL;DR cards available."));
      return;
    }

    for (const card of cards) {
      const article = el("article", "ig-tldr-card");
      article.setAttribute("data-tldr-card-id", card.id || "");

      const head = el("div", "ig-tldr-card-head");
      head.appendChild(el("h3", "ig-tldr-card-title", card.title || "Guide"));
      if (card.category) {
        head.appendChild(el("span", "ig-category-chip", card.category));
      }
      article.appendChild(head);

      if (card.summary) {
        article.appendChild(el("p", "ig-tldr-card-summary", card.summary));
      }

      if (Array.isArray(card.bullets) && card.bullets.length > 0) {
        const ul = el("ul", "ig-tldr-bullets");
        for (const bullet of card.bullets) {
          ul.appendChild(el("li", "", bullet));
        }
        article.appendChild(ul);
      }

      dom.tldrGrid.appendChild(article);
    }
  }

  function createSafeArchSheetLink(safeUrl, className, text = "") {
    const link = document.createElement("a");
    link.className = className;
    if (text) link.textContent = text;
    link.href = safeUrl;
    return link;
  }

  function renderInfoGuideArchitectureSheets(dom) {
    if (!dom.archSection || !dom.archGrid) return;
    clearNode(dom.archGrid);

    const items =
      infoGuideUi.data && Array.isArray(infoGuideUi.data.architecture_sheets)
        ? infoGuideUi.data.architecture_sheets
        : [];
    let count = 0;
    for (const item of items) {
      const safeUrl =
        typeof item?.image_url === "string" &&
        item.image_url.startsWith("/api/projects/nostromo-meta/screenshots/")
          ? item.image_url
          : "";
      if (!safeUrl) continue;

      const card = el("article", "ig-arch-card");
      card.setAttribute("data-arch-sheet-id", item.id || "");

      const thumbWrap = createSafeArchSheetLink(safeUrl, "ig-arch-thumb-wrap");
      thumbWrap.target = "_blank";
      thumbWrap.rel = "noopener noreferrer";
      thumbWrap.setAttribute("aria-label", `Open ${item.title || item.filename} full size`);

      const img = document.createElement("img");
      img.className = "ig-arch-thumb";
      img.src = safeUrl;
      img.alt = item.title || item.filename || "Architecture sheet";
      img.loading = "lazy";
      thumbWrap.appendChild(img);
      card.appendChild(thumbWrap);

      const body = el("div", "ig-arch-card-body");
      body.appendChild(el("h4", "ig-arch-card-title", item.title || item.filename || "Architecture Sheet"));
      if (item.caption) {
        body.appendChild(el("p", "ig-arch-card-caption", item.caption));
      }

      const actions = el("div", "ig-arch-card-actions");
      const openLink = createSafeArchSheetLink(safeUrl, "ig-arch-action-btn", "Open Full Size");
      openLink.target = "_blank";
      openLink.rel = "noopener noreferrer";
      actions.appendChild(openLink);

      const dlLink = createSafeArchSheetLink(safeUrl, "ig-arch-action-btn", "Download");
      dlLink.download = item.filename || "nostromo-sheet.jpg";
      actions.appendChild(dlLink);

      body.appendChild(actions);
      card.appendChild(body);
      dom.archGrid.appendChild(card);
      count += 1;
    }

    dom.archSection.classList.toggle("hidden", count === 0);
    if (dom.archCount) {
      dom.archCount.textContent = count ? `${count} printable sheet${count === 1 ? "" : "s"}` : "";
    }
  }

  function renderInfoGuideCategoryButtons(dom) {
    if (!dom.categoryFilters || typeof dom.categoryFilters.querySelectorAll !== "function") return;
    const btns = dom.categoryFilters.querySelectorAll("[data-ig-category]");
    for (const btn of btns) {
      const cat = btn.getAttribute("data-ig-category");
      const active = cat === infoGuideUi.category;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    }
    if (dom.searchClearBtn) {
      const hasQuery = Boolean(String(infoGuideUi.search || "").trim());
      dom.searchClearBtn.classList.toggle("hidden", !hasQuery);
    }
  }

  function renderInfoGuideReader(dom) {
    if (!dom.readerContent || !dom.readerHeader) return;
    clearNode(dom.readerContent);

    const selectedId = infoGuideUi.selectedSheetId;
    if (!selectedId) {
      dom.readerHeader.classList.add("hidden");
      dom.readerContent.appendChild(el("div", "ig-empty-state", "Select an info sheet to read."));
      return;
    }

    const detail = infoGuideUi.sheetCacheById[selectedId];
    const metaFallback =
      (infoGuideUi.data && Array.isArray(infoGuideUi.data.sheets)
        ? infoGuideUi.data.sheets.find((s) => s && s.id === selectedId)
        : null) || null;
    const headerInfo = detail || metaFallback;

    if (headerInfo) {
      dom.readerHeader.classList.remove("hidden");
      if (dom.readerTitle) dom.readerTitle.textContent = headerInfo.title || selectedId;
      if (dom.readerCategory) {
        dom.readerCategory.textContent = formatInfoGuideCategoryLabel(headerInfo.category);
        dom.readerCategory.className = `ig-category-chip is-${headerInfo.category || "playbook"}`;
      }
      if (dom.readerMeta) {
        const parts = [];
        if (headerInfo.source_label) parts.push(headerInfo.source_label);
        const updated = formatInfoGuideDate(headerInfo.updated_at);
        if (updated) parts.push(`updated ${updated}`);
        const size = formatInfoGuideBytes(headerInfo.size_bytes);
        if (size) parts.push(size);
        dom.readerMeta.textContent = parts.join(" · ");
      }
    } else {
      dom.readerHeader.classList.add("hidden");
    }

    if (infoGuideUi.sheetLoadingId === selectedId && !detail) {
      dom.readerContent.appendChild(el("div", "ig-empty-state", "Loading info sheet…"));
      return;
    }

    if (infoGuideUi.sheetError && !detail) {
      const errWrap = el("div", "ig-empty-state");
      errWrap.appendChild(el("p", "", infoGuideUi.sheetError));
      const retryBtn = el("button", "btn-secondary", "Retry");
      retryBtn.setAttribute("type", "button");
      retryBtn.addEventListener("click", () => void loadInfoSheetDetail(selectedId));
      errWrap.appendChild(retryBtn);
      dom.readerContent.appendChild(errWrap);
      return;
    }

    if (detail && typeof detail.content_md === "string") {
      if (typeof renderMarkdownToFragment === "function") {
        const rendered = el("div", "md-preview ig-reader-md");
        rendered.appendChild(renderMarkdownToFragment(detail.content_md, "(Empty sheet)"));
        dom.readerContent.appendChild(rendered);
      } else {
        dom.readerContent.appendChild(el("pre", "mono", detail.content_md));
      }
      if (dom.readerPane && typeof dom.readerPane.scrollTop === "number") {
        dom.readerPane.scrollTop = 0;
      }
    }
  }

  function renderInfoGuideSheetsList(dom) {
    if (!dom.sheetsList) return;
    clearNode(dom.sheetsList);

    if (infoGuideUi.loading && !infoGuideUi.data) {
      dom.sheetsList.appendChild(el("div", "ig-empty-state", "Loading info sheets…"));
      return;
    }

    const filtered = getFilteredInfoSheets();
    if (filtered.length === 0) {
      const empty = el("div", "ig-empty-state");
      const hasSearch = Boolean(String(infoGuideUi.search || "").trim());
      empty.appendChild(
        el(
          "span",
          "",
          hasSearch
            ? `No info sheets matched "${String(infoGuideUi.search).trim()}".`
            : "No info sheets available in this category."
        )
      );
      if (hasSearch || infoGuideUi.category !== "all") {
        const clearBtn = el("button", "btn-secondary ig-empty-clear-btn", "Clear filters");
        clearBtn.setAttribute("type", "button");
        clearBtn.addEventListener("click", () => {
          infoGuideUi.search = "";
          infoGuideUi.category = "all";
          if (dom.searchInput) dom.searchInput.value = "";
          renderInfoGuideModal();
        });
        empty.appendChild(clearBtn);
      }
      dom.sheetsList.appendChild(empty);
      return;
    }

    for (const sheet of filtered) {
      const btn = el("button", `ig-sheet-row${sheet.id === infoGuideUi.selectedSheetId ? " is-selected" : ""}`);
      btn.setAttribute("type", "button");
      btn.setAttribute("data-sheet-id", sheet.id);
      btn.setAttribute("aria-pressed", sheet.id === infoGuideUi.selectedSheetId ? "true" : "false");

      const top = el("div", "ig-sheet-row-top");
      top.appendChild(el("span", "ig-sheet-row-title", sheet.title || sheet.id));
      top.appendChild(
        el("span", `ig-category-chip is-${sheet.category || "playbook"}`, formatInfoGuideCategoryLabel(sheet.category))
      );
      btn.appendChild(top);

      if (sheet.tldr) {
        btn.appendChild(el("span", "ig-sheet-row-tldr", sheet.tldr));
      }

      btn.addEventListener("click", () => {
        void selectInfoGuideSheet(sheet.id, { openMobileReader: true });
      });
      dom.sheetsList.appendChild(btn);
    }
  }

  function renderInfoGuideModal() {
    const dom = getInfoGuideDom();
    if (dom.errorBanner) {
      if (infoGuideUi.error) {
        dom.errorBanner.textContent = infoGuideUi.error;
        dom.errorBanner.classList.remove("hidden");
      } else {
        dom.errorBanner.textContent = "";
        dom.errorBanner.classList.add("hidden");
      }
    }
    renderInfoGuideTabs(dom);
    renderInfoGuideTldrCards(dom);
    renderInfoGuideArchitectureSheets(dom);
    renderInfoGuideCategoryButtons(dom);
    renderInfoGuideSheetsList(dom);
    renderInfoGuideReader(dom);
  }

  async function loadInfoSheetDetail(sheetId) {
    if (!sheetId) return null;
    const seq = ++infoGuideUi.sheetRequestSeq;
    if (infoGuideUi.sheetCacheById[sheetId]) {
      infoGuideUi.sheetLoadingId = null;
      infoGuideUi.sheetError = null;
      renderInfoGuideReader(getInfoGuideDom());
      return infoGuideUi.sheetCacheById[sheetId];
    }

    infoGuideUi.sheetLoadingId = sheetId;
    infoGuideUi.sheetError = null;
    renderInfoGuideReader(getInfoGuideDom());

    try {
      const resp = await fetch(`/api/info-guide/sheets/${encodeURIComponent(sheetId)}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status} loading info sheet`);
      }
      const detail = await resp.json();
      if (seq !== infoGuideUi.sheetRequestSeq) return null;
      if (detail && detail.id) {
        infoGuideUi.sheetCacheById[detail.id] = detail;
      }
      infoGuideUi.sheetLoadingId = null;
      infoGuideUi.sheetError = null;
      renderInfoGuideReader(getInfoGuideDom());
      return detail;
    } catch (err) {
      if (seq !== infoGuideUi.sheetRequestSeq) return null;
      infoGuideUi.sheetLoadingId = null;
      infoGuideUi.sheetError =
        err && err.message ? err.message : "Failed to load info sheet.";
      renderInfoGuideReader(getInfoGuideDom());
      return null;
    }
  }

  async function selectInfoGuideSheet(sheetId, { openMobileReader = false } = {}) {
    if (!sheetId) return;
    infoGuideUi.selectedSheetId = sheetId;
    if (openMobileReader && isInfoGuideMobileViewport()) {
      setInfoGuideMobileView("reader", { pushHistory: true });
    }
    const dom = getInfoGuideDom();
    renderInfoGuideSheetsList(dom);
    await loadInfoSheetDetail(sheetId);
  }

  async function fetchInfoGuideIndex({ force = false } = {}) {
    if (infoGuideUi.data && !force) {
      renderInfoGuideModal();
      return infoGuideUi.data;
    }
    const seq = ++infoGuideUi.indexRequestSeq;
    infoGuideUi.loading = true;
    infoGuideUi.error = null;
    if (infoGuideUi.open) renderInfoGuideModal();

    try {
      const resp = await fetch("/api/info-guide", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status} loading Nostromo Guide`);
      }
      const payload = await resp.json();
      if (seq !== infoGuideUi.indexRequestSeq) return null;
      infoGuideUi.data = payload && typeof payload === "object" ? payload : null;
      infoGuideUi.loading = false;
      infoGuideUi.error = null;

      if (infoGuideUi.open) {
        renderInfoGuideModal();
        if (
          infoGuideUi.activeTab === "sheets" &&
          !infoGuideUi.selectedSheetId &&
          !isInfoGuideMobileViewport()
        ) {
          const filtered = getFilteredInfoSheets();
          if (filtered.length > 0) {
            void selectInfoGuideSheet(filtered[0].id, { openMobileReader: false });
          }
        }
      }
      return infoGuideUi.data;
    } catch (err) {
      if (seq !== infoGuideUi.indexRequestSeq) return null;
      infoGuideUi.loading = false;
      infoGuideUi.error =
        err && err.message ? err.message : "Failed to load Nostromo Guide.";
      if (infoGuideUi.open) renderInfoGuideModal();
      return null;
    }
  }

  function setInfoGuideTab(tabName) {
    const nextTab = tabName === "sheets" ? "sheets" : "tldr";
    infoGuideUi.activeTab = nextTab;
    if (nextTab === "tldr" && infoGuideUi.mobileView === "reader") {
      setInfoGuideMobileView("list", { fromPopstate: false });
    }
    renderInfoGuideModal();
    if (
      nextTab === "sheets" &&
      !infoGuideUi.selectedSheetId &&
      !isInfoGuideMobileViewport()
    ) {
      const filtered = getFilteredInfoSheets();
      if (filtered.length > 0) {
        void selectInfoGuideSheet(filtered[0].id, { openMobileReader: false });
      }
    }
  }

  function openInfoGuideModal({ triggerEl = null, initialTab = "tldr" } = {}) {
    const dom = getInfoGuideDom();
    if (!dom.backdrop || !dom.modal) return;
    if (typeof hideDarkTooltip === "function") hideDarkTooltip();

    infoGuideUi.open = true;
    infoGuideUi.activeTab = initialTab === "sheets" ? "sheets" : "tldr";
    infoGuideUi.mobileView = "list";
    infoGuideUi.mobileReaderHistoryPushed = false;
    state.infoGuideModalOpen = true;
    infoGuideUi.triggerEl = triggerEl || document.activeElement || null;

    if (!state.infoGuideHistoryPushed) {
      state.infoGuideHistoryPushed = pushModalHistoryEntry("__hqInfoGuideModal");
    }

    dom.backdrop.classList.remove("hidden");
    dom.backdrop.setAttribute("aria-hidden", "false");
    if (typeof syncModalBodyScrollLock === "function") {
      syncModalBodyScrollLock();
    }

    renderInfoGuideModal();
    if (typeof dom.modal.focus === "function") {
      dom.modal.focus();
    }
    void fetchInfoGuideIndex({ force: !infoGuideUi.data });
  }

  function closeInfoGuideModal({ restoreFocus = true, fromPopstate = false } = {}) {
    if (!infoGuideUi.open && !state.infoGuideModalOpen) return;
    const dom = getInfoGuideDom();
    infoGuideUi.open = false;
    state.infoGuideModalOpen = false;
    infoGuideUi.mobileView = "list";
    syncInfoGuideMobileViewAttr(dom);
    if (typeof hideDarkTooltip === "function") hideDarkTooltip();

    if (dom.backdrop) {
      dom.backdrop.classList.add("hidden");
      dom.backdrop.setAttribute("aria-hidden", "true");
    }

    if (typeof syncModalBodyScrollLock === "function") {
      syncModalBodyScrollLock();
    }

    const hadReaderEntry = infoGuideUi.mobileReaderHistoryPushed;
    const hadModalEntry = state.infoGuideHistoryPushed;
    infoGuideUi.mobileReaderHistoryPushed = false;
    state.infoGuideHistoryPushed = false;
    if (!fromPopstate && (hadReaderEntry || hadModalEntry)) {
      const historyKey = hadReaderEntry ? "__hqInfoGuideMobileReader" : "__hqInfoGuideModal";
      popModalHistoryEntry(historyKey, { steps: hadReaderEntry && hadModalEntry ? 2 : 1 });
    }

    const trigger = infoGuideUi.triggerEl;
    infoGuideUi.triggerEl = null;
    if (
      restoreFocus &&
      trigger &&
      trigger.isConnected !== false &&
      typeof trigger.focus === "function"
    ) {
      trigger.focus();
    }
  }

  function handleInfoGuidePopstate(evState) {
    if (!infoGuideUi.open && !state.infoGuideModalOpen) return false;
    const safeState = evState && typeof evState === "object" ? evState : {};
    if (!safeState.__hqInfoGuideModal) {
      closeInfoGuideModal({ restoreFocus: true, fromPopstate: true });
      return true;
    }
    if (infoGuideUi.mobileView === "reader" && !safeState.__hqInfoGuideMobileReader) {
      setInfoGuideMobileView("list", { fromPopstate: true });
      return true;
    }
    return false;
  }

  function bindInfoGuideEvents() {
    const dom = getInfoGuideDom();
    if (dom.openBtn) {
      dom.openBtn.addEventListener("click", () => {
        openInfoGuideModal({ triggerEl: dom.openBtn, initialTab: "tldr" });
      });
    }
    if (dom.closeBtn) {
      dom.closeBtn.addEventListener("click", () => {
        closeInfoGuideModal({ restoreFocus: true });
      });
    }
    if (dom.backdrop) {
      dom.backdrop.addEventListener("click", (event) => {
        if (event && event.target === dom.backdrop) {
          if (
            typeof lastModalWindowInteractAt === "number" &&
            Date.now() - lastModalWindowInteractAt < 250
          ) {
            return;
          }
          closeInfoGuideModal({ restoreFocus: true });
        }
      });
    }
    if (dom.tabSwitch && typeof dom.tabSwitch.querySelectorAll === "function") {
      const tabBtns = Array.from(dom.tabSwitch.querySelectorAll("[data-ig-tab]"));
      for (const btn of tabBtns) {
        btn.addEventListener("click", () => {
          const target = btn.getAttribute("data-ig-tab");
          if (target) setInfoGuideTab(target);
        });
      }
    }
    if (dom.categoryFilters && typeof dom.categoryFilters.querySelectorAll === "function") {
      const catBtns = dom.categoryFilters.querySelectorAll("[data-ig-category]");
      for (const btn of catBtns) {
        btn.addEventListener("click", () => {
          const cat = btn.getAttribute("data-ig-category") || "all";
          infoGuideUi.category = cat;
          renderInfoGuideCategoryButtons(dom);
          renderInfoGuideSheetsList(dom);
        });
      }
    }
    if (dom.searchInput) {
      dom.searchInput.addEventListener("input", () => {
        infoGuideUi.search = dom.searchInput.value || "";
        renderInfoGuideCategoryButtons(dom);
        renderInfoGuideSheetsList(dom);
      });
    }
    if (dom.searchClearBtn) {
      dom.searchClearBtn.addEventListener("click", () => {
        infoGuideUi.search = "";
        if (dom.searchInput) {
          dom.searchInput.value = "";
          dom.searchInput.focus();
        }
        renderInfoGuideCategoryButtons(dom);
        renderInfoGuideSheetsList(dom);
      });
    }
    if (dom.mobileBackBtn) {
      dom.mobileBackBtn.addEventListener("click", () => {
        setInfoGuideMobileView("list", { fromPopstate: false });
      });
    }
  }
