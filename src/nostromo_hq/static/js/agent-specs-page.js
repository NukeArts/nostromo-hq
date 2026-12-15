(() => {
  "use strict";

  if (typeof document === "undefined") {
    return;
  }
  const pageRoot = document.getElementById("agent-specs-page");
  if (
    !pageRoot ||
    typeof pageRoot.getAttribute !== "function" ||
    pageRoot.getAttribute("data-standalone") !== "agent-specs"
  ) {
    return;
  }

  const THEME_STORAGE_KEY = "nostromo-hq-theme";
  const TEXT_SIZE_STORAGE_KEY = "nostromo-hq-text-size";
  const DEFAULT_SPEC_ID = "global-rules";
  const SPECS_API_URL = "/api/info-guide/specs";

  if (typeof window.el !== "function") {
    window.el = function createStandaloneEl(tag, className, text) {
      const node = document.createElement(tag);
      if (className) {
        node.className = className;
      }
      if (text !== undefined && text !== null) {
        node.textContent = String(text);
      }
      return node;
    };
  }

  if (typeof window.setCustomTooltip !== "function") {
    window.setCustomTooltip = function setStandaloneTooltip(node, text) {
      if (!node || typeof node.setAttribute !== "function") {
        return;
      }
      if (text) {
        node.setAttribute("data-tooltip", String(text));
      }
    };
  }

  const backLink = document.getElementById("agent-specs-back-link");
  const textSizeBtn = document.getElementById("agent-specs-text-size-btn");
  const themeBtn = document.getElementById("agent-specs-theme-btn");
  const iconSun = document.getElementById("agent-specs-icon-sun");
  const iconMoon = document.getElementById("agent-specs-icon-moon");
  const stripEl = document.getElementById("agent-specs-strip");
  const errorEl = document.getElementById("agent-specs-error");
  const readerDot = document.getElementById("agent-specs-reader-dot");
  const readerTitle = document.getElementById("agent-specs-reader-title");
  const readerSource = document.getElementById("agent-specs-reader-source");
  const readerTldr = document.getElementById("agent-specs-reader-tldr");
  const readerBody = document.getElementById("agent-specs-reader-body");

  const pageState = {
    theme: "dark",
    textSize: "normal",
    specs: [],
    specsById: new Map(),
    buttonsById: new Map(),
    activeId: DEFAULT_SPEC_ID,
  };

  function readSavedTheme() {
    try {
      const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
      if (saved === "light" || saved === "dark") {
        return saved;
      }
    } catch (_err) {
      // ignore storage errors
    }
    const attr =
      document.documentElement && typeof document.documentElement.getAttribute === "function"
        ? document.documentElement.getAttribute("data-theme")
        : null;
    return attr === "light" ? "light" : "dark";
  }

  function readSavedTextSize() {
    try {
      const saved = window.localStorage.getItem(TEXT_SIZE_STORAGE_KEY);
      if (saved === "large") {
        return "large";
      }
    } catch (_err) {
      // ignore storage errors
    }
    const attr =
      document.documentElement && typeof document.documentElement.getAttribute === "function"
        ? document.documentElement.getAttribute("data-text-size")
        : null;
    return attr === "large" ? "large" : "normal";
  }

  function syncBackLinkHref() {
    if (!backLink) {
      return;
    }
    const query = `?theme=${encodeURIComponent(pageState.theme)}&textSize=${encodeURIComponent(pageState.textSize)}`;
    backLink.href = `/${query}`;
  }

  function applyTheme(theme) {
    const normalized = theme === "light" ? "light" : "dark";
    pageState.theme = normalized;
    document.documentElement.setAttribute("data-theme", normalized);
    const cs = document.querySelector('meta[name="color-scheme"]');
    if (cs) {
      cs.setAttribute("content", normalized);
    }
    const tc = document.querySelector('meta[name="theme-color"]');
    if (tc) {
      tc.setAttribute("content", normalized === "light" ? "#f5f7fb" : "#0b1017");
    }
    const isLight = normalized === "light";
    if (themeBtn) {
      themeBtn.setAttribute("aria-pressed", String(isLight));
      themeBtn.setAttribute(
        "aria-label",
        isLight ? "Switch to dark theme" : "Switch to light theme"
      );
    }
    if (iconSun) {
      iconSun.classList.toggle("hidden", isLight);
    }
    if (iconMoon) {
      iconMoon.classList.toggle("hidden", !isLight);
    }
    syncBackLinkHref();
  }

  function applyTextSize(size) {
    const normalized = size === "large" ? "large" : "normal";
    pageState.textSize = normalized;
    const isLarge = normalized === "large";
    if (isLarge) {
      document.documentElement.setAttribute("data-text-size", "large");
    } else {
      document.documentElement.removeAttribute("data-text-size");
    }
    if (textSizeBtn) {
      textSizeBtn.textContent = isLarge ? "A−" : "A+";
      textSizeBtn.classList.toggle("is-active", isLarge);
      textSizeBtn.setAttribute("aria-pressed", String(isLarge));
      textSizeBtn.setAttribute(
        "aria-label",
        isLarge ? "Use standard reading text size" : "Use larger reading text size"
      );
    }
    syncBackLinkHref();
  }

  function clearErrorBanner() {
    if (!errorEl) {
      return;
    }
    errorEl.classList.add("hidden");
    errorEl.replaceChildren();
  }

  function showErrorBanner(message, onRetry) {
    if (!errorEl) {
      return;
    }
    const textNode = window.el("p", "agent-specs-error-text", message);
    const retryBtn = window.el("button", "agent-specs-btn agent-specs-retry-btn", "Retry");
    retryBtn.type = "button";
    retryBtn.addEventListener("click", () => {
      if (typeof onRetry === "function") {
        onRetry();
      }
    });
    errorEl.replaceChildren(textNode, retryBtn);
    errorEl.classList.remove("hidden");
  }

  function parseHashSpecId() {
    const raw = (window.location.hash || "").replace(/^#/, "").trim().toLowerCase();
    if (raw && pageState.specsById.has(raw)) {
      return raw;
    }
    if (pageState.specsById.has(DEFAULT_SPEC_ID)) {
      return DEFAULT_SPEC_ID;
    }
    return pageState.specs.length > 0 ? pageState.specs[0].id : DEFAULT_SPEC_ID;
  }

  function renderSpecButtons() {
    if (!stripEl) {
      return;
    }
    const frag = document.createDocumentFragment();
    pageState.buttonsById.clear();
    for (const spec of pageState.specs) {
      const btn = window.el("button", "agent-specs-agent-btn");
      btn.type = "button";
      btn.dataset.specId = spec.id;
      btn.setAttribute("aria-pressed", "false");

      const dot = window.el("span", "agent-specs-role-dot");
      dot.setAttribute("data-role-color", spec.role_color || "global");
      dot.setAttribute("aria-hidden", "true");

      const label = window.el("span", "agent-specs-agent-label", spec.label || spec.id);
      btn.appendChild(dot);
      btn.appendChild(label);

      btn.addEventListener("click", () => {
        selectSpec(spec.id, { updateHash: true });
      });

      pageState.buttonsById.set(spec.id, btn);
      frag.appendChild(btn);
    }
    stripEl.replaceChildren(frag);
  }

  function updateActiveButton(specId) {
    for (const [id, btn] of pageState.buttonsById.entries()) {
      const active = id === specId;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    }
  }

  function renderSpecContent(spec) {
    if (readerDot) {
      readerDot.setAttribute("data-role-color", spec.role_color || "global");
    }
    if (readerTitle) {
      readerTitle.textContent = spec.label || spec.id;
    }
    if (readerSource) {
      readerSource.textContent = spec.source_path || "";
      readerSource.classList.toggle("hidden", !spec.source_path);
    }
    if (readerTldr) {
      readerTldr.textContent = spec.tldr || "";
      readerTldr.classList.toggle("hidden", !spec.tldr);
    }

    if (!spec.available) {
      showErrorBanner(
        spec.error || `Specification "${spec.label || spec.id}" is currently unavailable.`,
        loadSpecs
      );
      if (readerBody) {
        const empty = window.el(
          "p",
          "md-empty",
          "This specification could not be read from disk. Use Retry to check again."
        );
        readerBody.replaceChildren(empty);
      }
      return;
    }

    clearErrorBanner();
    if (!readerBody) {
      return;
    }
    if (typeof window.renderMarkdownToFragment === "function") {
      const frag = window.renderMarkdownToFragment(spec.content || "", "(Empty specification)");
      readerBody.replaceChildren(frag);
    } else {
      const fallback = window.el("pre", "md-code-block", spec.content || "");
      readerBody.replaceChildren(fallback);
    }
  }

  function selectSpec(requestedId, options = {}) {
    const resolvedId = pageState.specsById.has(requestedId)
      ? requestedId
      : parseHashSpecId();
    const spec = pageState.specsById.get(resolvedId);
    if (!spec) {
      return;
    }
    pageState.activeId = resolvedId;
    updateActiveButton(resolvedId);
    renderSpecContent(spec);

    if (options.updateHash) {
      const targetHash = `#${resolvedId}`;
      if (window.location.hash !== targetHash) {
        window.location.hash = targetHash;
      }
    }
  }

  async function loadSpecs() {
    clearErrorBanner();
    try {
      const response = await window.fetch(SPECS_API_URL, {
        cache: "no-store",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      const payload = await response.json();
      const specs = Array.isArray(payload && payload.specs) ? payload.specs : [];
      if (specs.length === 0) {
        throw new Error("No agent specifications returned.");
      }
      pageState.specs = specs;
      pageState.specsById = new Map(specs.map((item) => [item.id, item]));
      renderSpecButtons();
      selectSpec(parseHashSpecId(), { updateHash: false });
    } catch (err) {
      const detail = err && err.message ? err.message : "Network error";
      showErrorBanner(`Could not load agent specifications (${detail}).`, loadSpecs);
      if (readerTitle) {
        readerTitle.textContent = "Unavailable";
      }
      if (readerSource) {
        readerSource.textContent = "";
        readerSource.classList.add("hidden");
      }
      if (readerTldr) {
        readerTldr.textContent = "";
        readerTldr.classList.add("hidden");
      }
      if (readerBody) {
        readerBody.replaceChildren(
          window.el("p", "md-empty", "Failed to load specifications. Tap Retry to try again.")
        );
      }
    }
  }

  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      const next = pageState.theme === "light" ? "dark" : "light";
      applyTheme(next);
      try {
        window.localStorage.setItem(THEME_STORAGE_KEY, next);
      } catch (_err) {
        // ignore storage errors
      }
    });
  }

  if (textSizeBtn) {
    textSizeBtn.addEventListener("click", () => {
      const next = pageState.textSize === "large" ? "normal" : "large";
      applyTextSize(next);
      try {
        window.localStorage.setItem(TEXT_SIZE_STORAGE_KEY, next);
      } catch (_err) {
        // ignore storage errors
      }
    });
  }

  window.addEventListener("hashchange", () => {
    if (pageState.specs.length > 0) {
      selectSpec(parseHashSpecId(), { updateHash: false });
    }
  });

  applyTheme(readSavedTheme());
  applyTextSize(readSavedTextSize());
  loadSpecs();
})();
