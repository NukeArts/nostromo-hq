  function buildTicketsBaseUrl() {
    const loc = typeof window !== "undefined" && window.location ? window.location : null;
    const proto = loc && loc.protocol === "https:" ? "https:" : "http:";
    const host = (loc && loc.hostname) || "localhost";
    return `${proto}//${host}:8081`;
  }

  function openTicketInTracker(ticketKey, options = {}) {
    const base = buildTicketsBaseUrl();
    const cleaned = typeof ticketKey === "string" ? ticketKey.trim() : "";
    const theme = state.theme === "light" ? "light" : "dark";
    const textSize = state.textSize === "large" ? "large" : "normal";
    const query = `?theme=${encodeURIComponent(theme)}&textSize=${encodeURIComponent(textSize)}`;
    const url = cleaned ? `${base}/${query}#${encodeURIComponent(cleaned)}` : `${base}/${query}`;
    const forceNewTab = Boolean(options && options.newTab);
    if (typeof window === "undefined") {
      return;
    }
    if (!forceNewTab && window.location && typeof window.location.assign === "function") {
      window.location.assign(url);
      return;
    }
    if (typeof window.open === "function") {
      window.open(url, "_blank", "noopener,noreferrer");
    }
  }

  function buildAgentSpecsUrl() {
    const theme = state.theme === "light" ? "light" : "dark";
    const textSize = state.textSize === "large" ? "large" : "normal";
    return `/agent-specs?theme=${encodeURIComponent(theme)}&textSize=${encodeURIComponent(textSize)}`;
  }

  function openAgentSpecsPage(options = {}) {
    const url = buildAgentSpecsUrl();
    const forceNewTab = Boolean(options && options.newTab);
    if (typeof window === "undefined") {
      return;
    }
    if (!forceNewTab && window.location && typeof window.location.assign === "function") {
      window.location.assign(url);
      return;
    }
    if (typeof window.open === "function") {
      window.open(url, "_blank", "noopener,noreferrer");
    }
  }

