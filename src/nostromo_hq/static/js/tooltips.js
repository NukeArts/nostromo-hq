  let activeTooltipEl = null;
  let activeTooltipTrigger = null;

  function ensureDarkTooltipElement() {
    if (activeTooltipEl) {
      return activeTooltipEl;
    }
    const existing = document.getElementById("nostromo-tooltip");
    if (existing && existing.parentNode) {
      activeTooltipEl = existing;
      return activeTooltipEl;
    }
    const tip = el("div", "nostromo-tooltip hidden");
    tip.id = "nostromo-tooltip";
    tip.setAttribute("role", "tooltip");
    if (document.body && typeof document.body.appendChild === "function") {
      document.body.appendChild(tip);
    }
    activeTooltipEl = tip;
    return tip;
  }

  function hideDarkTooltip() {
    const prevTrigger = activeTooltipTrigger;
    activeTooltipTrigger = null;
    if (prevTrigger && typeof prevTrigger.getAttribute === "function") {
      const existing = String(prevTrigger.getAttribute("aria-describedby") || "").trim();
      if (existing) {
        const remaining = existing
          .split(/\s+/)
          .filter((token) => token && token !== "nostromo-tooltip");
        if (remaining.length > 0) {
          if (typeof prevTrigger.setAttribute === "function") {
            prevTrigger.setAttribute("aria-describedby", remaining.join(" "));
          }
        } else if (typeof prevTrigger.removeAttribute === "function") {
          prevTrigger.removeAttribute("aria-describedby");
        }
      }
    }
    if (!activeTooltipEl) {
      return;
    }
    activeTooltipEl.classList.add("hidden");
    activeTooltipEl.classList.remove("is-compact-hint");
    activeTooltipEl.textContent = "";
    if (activeTooltipEl.style) {
      activeTooltipEl.style.left = "0px";
      activeTooltipEl.style.top = "0px";
    }
  }

  function positionDarkTooltip(trigger, tip) {
    if (
      !trigger ||
      !tip ||
      !tip.style ||
      typeof trigger.getBoundingClientRect !== "function" ||
      typeof tip.getBoundingClientRect !== "function"
    ) {
      return;
    }
    // Reset coordinates before measuring so CSS shrink-to-fit never constrains width to a stale right-edge `left`.
    tip.style.left = "0px";
    tip.style.top = "0px";
    const margin = 8;
    const rect = trigger.getBoundingClientRect();
    const tipRect = tip.getBoundingClientRect();
    const vw = typeof window.innerWidth === "number" && window.innerWidth > 0 ? window.innerWidth : 1440;
    const vh = typeof window.innerHeight === "number" && window.innerHeight > 0 ? window.innerHeight : 900;

    let top = rect.top - tipRect.height - margin;
    if (top < margin) {
      top = rect.bottom + margin;
    }
    const maxTop = Math.max(margin, vh - tipRect.height - margin);
    top = Math.floor(Math.max(margin, Math.min(top, maxTop)));

    let left = rect.left + (rect.width - tipRect.width) / 2;
    const maxLeft = Math.max(margin, vw - tipRect.width - margin);
    left = Math.floor(Math.max(margin, Math.min(left, maxLeft)));

    tip.style.top = `${top}px`;
    tip.style.left = `${left}px`;
  }

