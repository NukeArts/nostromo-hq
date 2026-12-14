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

  function showDarkTooltip(trigger) {
    if (!trigger || typeof trigger.getAttribute !== "function") {
      return;
    }
    const text = String(trigger.getAttribute("data-tooltip") || "").trim();
    if (!text) {
      hideDarkTooltip();
      return;
    }
    if (activeTooltipTrigger && activeTooltipTrigger !== trigger) {
      const prevTrigger = activeTooltipTrigger;
      if (typeof prevTrigger.getAttribute === "function") {
        const prevExisting = String(prevTrigger.getAttribute("aria-describedby") || "").trim();
        if (prevExisting) {
          const remaining = prevExisting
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
    }
    const tip = ensureDarkTooltipElement();
    activeTooltipTrigger = trigger;
    if (typeof trigger.setAttribute === "function") {
      const existing = String(trigger.getAttribute("aria-describedby") || "").trim();
      const tokens = existing ? existing.split(/\s+/).filter(Boolean) : [];
      if (!tokens.includes("nostromo-tooltip")) {
        tokens.push("nostromo-tooltip");
        trigger.setAttribute("aria-describedby", tokens.join(" "));
      }
    }
    const isCompactHint =
      (typeof trigger.getAttribute === "function" &&
        trigger.getAttribute("data-tooltip-compact") === "true") ||
      Boolean(typeof trigger.closest === "function" && trigger.closest("#panel-containers"));
    if (isCompactHint) {
      tip.classList.add("is-compact-hint");
    } else {
      tip.classList.remove("is-compact-hint");
    }
    tip.textContent = text;
    tip.classList.remove("hidden");
    positionDarkTooltip(trigger, tip);
  }

  function findTooltipTrigger(node) {
    let cur = node;
    while (cur && cur.nodeType === 1) {
      if (
        typeof cur.getAttribute === "function" &&
        String(cur.getAttribute("data-tooltip") || "").trim()
      ) {
        return cur;
      }
      cur = cur.parentElement || cur.parentNode;
    }
    return null;
  }

  function setCustomTooltip(node, tooltipText, ariaLabel = null) {
    if (!node) {
      return;
    }
    if (typeof node.removeAttribute === "function") {
      node.removeAttribute("title");
    }
    const cleaned = tooltipText === null || tooltipText === undefined ? "" : String(tooltipText).trim();
    if (cleaned) {
      if (typeof node.setAttribute === "function") {
        node.setAttribute("data-tooltip", cleaned);
      }
    } else if (typeof node.removeAttribute === "function") {
      node.removeAttribute("data-tooltip");
    }
    if (ariaLabel !== null && ariaLabel !== undefined) {
      const cleanedAria = String(ariaLabel).trim();
      if (cleanedAria && typeof node.setAttribute === "function") {
        node.setAttribute("aria-label", cleanedAria);
      }
    }
    if (typeof activeTooltipTrigger !== "undefined" && activeTooltipTrigger === node) {
      if (cleaned) {
        if (
          typeof ensureDarkTooltipElement === "function" &&
          typeof positionDarkTooltip === "function"
        ) {
          const tip = ensureDarkTooltipElement();
          tip.textContent = cleaned;
          tip.classList.remove("hidden");
          positionDarkTooltip(node, tip);
        }
      } else if (typeof hideDarkTooltip === "function") {
        hideDarkTooltip();
      }
    }
  }

  function initDarkTooltipController() {
    if (typeof document.addEventListener !== "function") {
      return;
    }
    document.addEventListener("mouseover", (event) => {
      const trigger = findTooltipTrigger(event && event.target);
      if (trigger) {
        showDarkTooltip(trigger);
      }
    });
    document.addEventListener("mouseout", (event) => {
      if (!activeTooltipTrigger) {
        return;
      }
      const nextTrigger = findTooltipTrigger(event && event.relatedTarget);
      if (nextTrigger && nextTrigger === activeTooltipTrigger) {
        return;
      }
      if (nextTrigger) {
        showDarkTooltip(nextTrigger);
      } else {
        hideDarkTooltip();
      }
    });
    document.addEventListener("focusin", (event) => {
      const trigger = findTooltipTrigger(event && event.target);
      if (!trigger) {
        hideDarkTooltip();
        return;
      }
      if (typeof trigger.matches === "function") {
        let isFocusVisible = true;
        try {
          isFocusVisible = trigger.matches(":focus-visible");
        } catch {
          isFocusVisible = true;
        }
        if (!isFocusVisible) {
          hideDarkTooltip();
          return;
        }
      }
      showDarkTooltip(trigger);
    });
    document.addEventListener("focusout", (event) => {
      const nextTrigger = findTooltipTrigger(event && event.relatedTarget);
      if (nextTrigger && nextTrigger === activeTooltipTrigger) {
        return;
      }
      hideDarkTooltip();
    });
    document.addEventListener("pointerdown", hideDarkTooltip, true);
    if (typeof window.addEventListener === "function") {
      window.addEventListener("scroll", hideDarkTooltip, true);
      window.addEventListener("resize", () => {
        hideDarkTooltip();
        if (state.activeTab === "boss" && typeof scheduleWorkflowBounceAlignment === "function") {
          const graphEl = els.bossWorkflowGraph || document.getElementById("boss-workflow-graph");
          scheduleWorkflowBounceAlignment(graphEl);
        }
      });
    }
  }

