  /* ========================================================================
     Mobile Swipe-Left Gesture to Open Uber Agent Drawer (TKT-0141)
     ======================================================================== */

  const UBER_SWIPE_OPEN_MAX_VIEWPORT_WIDTH = 960;
  const UBER_SWIPE_OPEN_DRAG_PREVIEW_DX = -14;
  const UBER_SWIPE_OPEN_COMMIT_DX = -56;
  const UBER_SWIPE_OPEN_SLOPE_RATIO = 1.4;
  const UBER_SWIPE_OPEN_VERTICAL_ABORT_DY = 14;
  const UBER_SWIPE_OPEN_OVERLAY_IDS = [
    "uber-agent-lightbox",
    "board-screenshot-lightbox",
    "project-overview-backdrop",
    "boss-dialogue-modal-backdrop",
    "design-studio-backdrop",
    "metrics-report-backdrop",
    "archived-projects-backdrop",
    "sec-audit-backdrop",
    "ref-audit-backdrop",
    "overnight-window-popover",
  ];
  const UBER_SWIPE_OPEN_OVERLAY_SELECTOR =
    ".project-modal-backdrop, .boss-dialogue-modal-backdrop, .ds-backdrop, .uber-lightbox, .board-lightbox, .overnight-window-popover";

  function elementHasCssClass(node, className) {
    if (!node || !className) return false;
    if (node.classList && typeof node.classList.contains === "function" && node.classList.contains(className)) {
      return true;
    }
    if (typeof node.getAttribute === "function") {
      const rawClass = node.getAttribute("class");
      if (typeof rawClass === "string" && rawClass) {
        return rawClass.trim().split(/\s+/).includes(className);
      }
    }
    return false;
  }

  function getParentElementNode(node) {
    if (!node) return null;
    if (node.parentElement && node.parentElement.nodeType === 1) return node.parentElement;
    if (node.parentNode && node.parentNode.nodeType === 1) return node.parentNode;
    return null;
  }

  function isUberSwipeOpenViewport() {
    if (typeof window === "undefined") return false;
    if (
      typeof window.innerWidth === "number" &&
      Number.isFinite(window.innerWidth) &&
      window.innerWidth <= UBER_SWIPE_OPEN_MAX_VIEWPORT_WIDTH
    ) {
      return true;
    }
    if (typeof window.matchMedia === "function") {
      try {
        return Boolean(window.matchMedia("(pointer: coarse)").matches);
      } catch (_err) {
        return false;
      }
    }
    return false;
  }

  function isOverlayElementVisible(node) {
    if (!node || node === els.uberAgentDrawer) return false;
    let cursor = node;
    while (cursor && cursor.nodeType === 1) {
      if (cursor.hidden === true || elementHasCssClass(cursor, "hidden")) return false;
      if (
        cursor.style &&
        (cursor.style.display === "none" || cursor.style.visibility === "hidden")
      ) {
        return false;
      }
      if (typeof window !== "undefined" && typeof window.getComputedStyle === "function") {
        try {
          const cs = window.getComputedStyle(cursor);
          if (cs && (cs.display === "none" || cs.visibility === "hidden")) return false;
        } catch (_styleErr) {
          // ignore non-DOM nodes in test harnesses
        }
      }
      cursor = getParentElementNode(cursor);
    }
    return true;
  }

  function isAnyOverlayOrModalOpen() {
    if (typeof document !== "undefined") {
      const rootEl = document.documentElement;
      const bodyEl = document.body;
      if (
        elementHasCssClass(rootEl, "is-modal-open") ||
        elementHasCssClass(rootEl, "has-open-modal") ||
        elementHasCssClass(bodyEl, "is-modal-open") ||
        elementHasCssClass(bodyEl, "has-open-modal")
      ) {
        return true;
      }
    }

    if (
      state.projectModalOpen ||
      state.bossDialogueModalOpen ||
      state.metricsReportModalOpen ||
      state.archivedProjectsModalOpen ||
      (state.designStudio && state.designStudio.open) ||
      (state.boardLightbox && state.boardLightbox.open) ||
      (state.uberAgent && state.uberAgent.lightboxOpen) ||
      (typeof secAuditUi !== "undefined" && secAuditUi && secAuditUi.modalOpen) ||
      (typeof refAuditUi !== "undefined" && refAuditUi && refAuditUi.modalOpen)
    ) {
      return true;
    }

    if (typeof document !== "undefined" && typeof document.getElementById === "function") {
      for (const id of UBER_SWIPE_OPEN_OVERLAY_IDS) {
        const node = document.getElementById(id);
        if (node && isOverlayElementVisible(node)) {
          return true;
        }
      }
    }

    if (typeof document !== "undefined" && typeof document.querySelectorAll === "function") {
      try {
        const overlays = document.querySelectorAll(UBER_SWIPE_OPEN_OVERLAY_SELECTOR);
        for (const node of overlays) {
          if (isOverlayElementVisible(node)) {
            return true;
          }
        }
        const dialogs = document.querySelectorAll('[role="dialog"][aria-modal="true"]');
        for (const dialog of dialogs) {
          if (isOverlayElementVisible(dialog)) {
            return true;
          }
        }
      } catch (_selErr) {
        // ignore selector errors in minimal DOM mocks
      }
    }

    return false;
  }

  function isFormControlOrEditableElement(node) {
    if (!node || node.nodeType !== 1) {
      return false;
    }
    const tag = typeof node.tagName === "string" ? node.tagName.toUpperCase() : "";
    if (
      tag === "INPUT" ||
      tag === "TEXTAREA" ||
      tag === "SELECT" ||
      tag === "OPTION" ||
      tag === "OPTGROUP"
    ) {
      return true;
    }
    if (tag === "BUTTON") {
      const btnType =
        typeof node.getAttribute === "function"
          ? String(node.getAttribute("type") || node.type || "").toLowerCase()
          : String(node.type || "").toLowerCase();
      if (btnType === "range") {
        return true;
      }
    }
    if (typeof node.getAttribute === "function") {
      const role = String(node.getAttribute("role") || "").toLowerCase();
      if (role === "slider") {
        return true;
      }
      const editableAttr = node.getAttribute("contenteditable");
      if (editableAttr !== null && editableAttr !== undefined) {
        const normalized = String(editableAttr).trim().toLowerCase();
        if (normalized === "" || normalized === "true" || normalized === "plaintext-only") {
          return true;
        }
      }
    }
    return node.isContentEditable === true;
  }

  function isInteractiveChartOrTimelineElement(node) {
    if (!node || node.nodeType !== 1) {
      return false;
    }
    if (
      elementHasCssClass(node, "timeline-scroller") ||
      elementHasCssClass(node, "timeline-viewport") ||
      elementHasCssClass(node, "metrics-chart-svg") ||
      elementHasCssClass(node, "metrics-chart-canvas") ||
      elementHasCssClass(node, "cpu-sparkline-svg") ||
      elementHasCssClass(node, "workflow-fork-svg")
    ) {
      return true;
    }
    if (typeof node.getAttribute === "function") {
      if (
        node.getAttribute("data-pan-zoom") === "true" ||
        node.getAttribute("data-chart-interactive") === "true"
      ) {
        return true;
      }
    }
    const tag = typeof node.tagName === "string" ? node.tagName.toUpperCase() : "";
    if (tag === "SVG" && typeof node.getAttribute === "function") {
      const cls = String(node.getAttribute("class") || "");
      if (/\b(?:metrics-chart|chart|sparkline|timeline|pan-zoom)\S*/i.test(cls)) {
        return true;
      }
    }
    return false;
  }

  function isHorizontallyScrollableAncestor(node) {
    if (
      !node ||
      node.nodeType !== 1 ||
      (typeof document !== "undefined" &&
        (node === document.body || node === document.documentElement))
    ) {
      return false;
    }
    const hasOverflow =
      typeof node.scrollWidth === "number" &&
      typeof node.clientWidth === "number" &&
      node.scrollWidth > node.clientWidth + 1;
    if (!hasOverflow) {
      return false;
    }

    const tag = typeof node.tagName === "string" ? node.tagName.toUpperCase() : "";
    const isExplicitScroller =
      tag === "PRE" ||
      tag === "CODE" ||
      tag === "TABLE" ||
      elementHasCssClass(node, "tab-bar") ||
      elementHasCssClass(node, "timeline-scroller") ||
      elementHasCssClass(node, "table-scroll") ||
      elementHasCssClass(node, "table-wrap") ||
      elementHasCssClass(node, "md-table-wrap") ||
      elementHasCssClass(node, "workflow-graph-rail") ||
      elementHasCssClass(node, "uber-attachments-preview");
    if (isExplicitScroller) {
      return true;
    }

    let overflowX = "";
    if (typeof window !== "undefined" && typeof window.getComputedStyle === "function") {
      try {
        const cs = window.getComputedStyle(node);
        overflowX = cs && typeof cs.overflowX === "string" ? cs.overflowX : "";
      } catch (_styleErr) {
        overflowX = "";
      }
    }
    if (!overflowX && node.style && typeof node.style.overflowX === "string") {
      overflowX = node.style.overflowX;
    }
    return overflowX === "auto" || overflowX === "scroll" || overflowX === "overlay";
  }

  function isSuppressedUberSwipeOpenTarget(targetNode) {
    let cursor =
      targetNode && targetNode.nodeType === 1 ? targetNode : getParentElementNode(targetNode);
    while (cursor && cursor.nodeType === 1) {
      if (cursor === els.uberAgentDrawer) {
        return true;
      }
      if (
        isFormControlOrEditableElement(cursor) ||
        isInteractiveChartOrTimelineElement(cursor) ||
        isHorizontallyScrollableAncestor(cursor)
      ) {
        return true;
      }
      cursor = getParentElementNode(cursor);
    }
    return false;
  }

  function resolveUberDrawerWidthPx() {
    if (
      els.uberAgentDrawer &&
      typeof els.uberAgentDrawer.offsetWidth === "number" &&
      els.uberAgentDrawer.offsetWidth > 0
    ) {
      return els.uberAgentDrawer.offsetWidth;
    }
    const vw =
      typeof window !== "undefined" &&
      typeof window.innerWidth === "number" &&
      window.innerWidth > 0
        ? window.innerWidth
        : 390;
    return vw <= 640 ? vw : Math.min(420, Math.round(vw * 0.92));
  }

  function readSingleTouchPoint(touchList) {
    if (!touchList || touchList.length !== 1) {
      return null;
    }
    const touch = touchList[0];
    if (!touch || typeof touch.clientX !== "number" || typeof touch.clientY !== "number") {
      return null;
    }
    return { clientX: touch.clientX, clientY: touch.clientY };
  }

  function resetUberSwipePreview(wasDragging) {
    if (wasDragging && !state.uberAgent.open && els.uberAgentDrawer) {
      els.uberAgentDrawer.classList.remove("is-dragging");
      els.uberAgentDrawer.classList.add("hidden");
      els.uberAgentDrawer.setAttribute("aria-hidden", "true");
      if (els.uberAgentDrawer.style) {
        els.uberAgentDrawer.style.transform = "";
      }
    }
  }

  function handleUberSwipeOpenTouchStart(event, gesture, cancelDragPreview) {
    if (gesture.dragging) {
      cancelDragPreview();
    }
    const touch = event ? readSingleTouchPoint(event.touches) : null;
    if (
      state.uberAgent.open ||
      !isUberSwipeOpenViewport() ||
      !touch ||
      isAnyOverlayOrModalOpen() ||
      isSuppressedUberSwipeOpenTarget(event.target)
    ) {
      gesture.tracking = false;
      return;
    }
    gesture.tracking = true;
    gesture.dragging = false;
    gesture.startX = touch.clientX;
    gesture.startY = touch.clientY;
    gesture.lastDx = 0;
    gesture.lastDy = 0;
    gesture.drawerWidth = 0;
  }

  function handleUberSwipeOpenTouchMove(event, gesture, cancelDragPreview) {
    if (!gesture.tracking) {
      return;
    }
    const touch = event ? readSingleTouchPoint(event.touches) : null;
    if (state.uberAgent.open || isAnyOverlayOrModalOpen() || !touch) {
      cancelDragPreview();
      return;
    }
    const dx = touch.clientX - gesture.startX;
    const dy = touch.clientY - gesture.startY;
    gesture.lastDx = dx;
    gesture.lastDy = dy;

    if (!gesture.dragging) {
      if (dx >= 14) {
        gesture.tracking = false;
        return;
      }
      if (
        Math.abs(dy) >= UBER_SWIPE_OPEN_VERTICAL_ABORT_DY &&
        Math.abs(dx) <= Math.abs(dy) * UBER_SWIPE_OPEN_SLOPE_RATIO
      ) {
        gesture.tracking = false;
        return;
      }
      if (
        dx <= UBER_SWIPE_OPEN_DRAG_PREVIEW_DX &&
        Math.abs(dx) > Math.abs(dy) * UBER_SWIPE_OPEN_SLOPE_RATIO
      ) {
        gesture.dragging = true;
        els.uberAgentDrawer.classList.remove("hidden");
        els.uberAgentDrawer.classList.add("is-dragging");
        gesture.drawerWidth = resolveUberDrawerWidthPx();
      }
    }

    if (gesture.dragging && els.uberAgentDrawer.style) {
      const widthPx = gesture.drawerWidth || resolveUberDrawerWidthPx();
      const offsetPx = Math.min(widthPx, Math.max(0, widthPx + dx));
      els.uberAgentDrawer.style.transform = `translateX(${offsetPx}px)`;
    }
  }

  function handleUberSwipeOpenTouchEnd(event, gesture, cancelDragPreview) {
    if (!gesture.tracking) {
      return;
    }
    if (event && event.touches && event.touches.length > 0) {
      cancelDragPreview();
      return;
    }
    let finalDx = gesture.lastDx;
    let finalDy = gesture.lastDy;
    const endTouch = event ? readSingleTouchPoint(event.changedTouches) : null;
    if (endTouch) {
      finalDx = endTouch.clientX - gesture.startX;
      finalDy = endTouch.clientY - gesture.startY;
    }
    const wasDragging = gesture.dragging;
    gesture.tracking = false;
    gesture.dragging = false;
    gesture.lastDx = 0;
    gesture.lastDy = 0;

    const shouldOpen =
      !state.uberAgent.open &&
      !isAnyOverlayOrModalOpen() &&
      finalDx <= UBER_SWIPE_OPEN_COMMIT_DX &&
      Math.abs(finalDx) > Math.abs(finalDy) * UBER_SWIPE_OPEN_SLOPE_RATIO;

    els.uberAgentDrawer.classList.remove("is-dragging");
    if (els.uberAgentDrawer.style) {
      els.uberAgentDrawer.style.transform = "";
    }

    if (shouldOpen) {
      openUberAgentDrawer({ focusInput: false });
    } else if (wasDragging && !state.uberAgent.open) {
      els.uberAgentDrawer.classList.add("hidden");
      els.uberAgentDrawer.setAttribute("aria-hidden", "true");
    }
  }

  function bindUberAgentSwipeOpenGesture() {
    if (
      typeof document === "undefined" ||
      typeof document.addEventListener !== "function" ||
      !els.uberAgentDrawer ||
      !els.uberAgentToggleBtn
    ) {
      return;
    }

    const gesture = {
      tracking: false,
      dragging: false,
      startX: 0,
      startY: 0,
      lastDx: 0,
      lastDy: 0,
      drawerWidth: 0,
    };

    const cancelDragPreview = () => {
      const wasDragging = gesture.dragging;
      gesture.tracking = false;
      gesture.dragging = false;
      gesture.lastDx = 0;
      gesture.lastDy = 0;
      resetUberSwipePreview(wasDragging);
    };

    const onTouchStart = (event) => handleUberSwipeOpenTouchStart(event, gesture, cancelDragPreview);
    const onTouchMove = (event) => handleUberSwipeOpenTouchMove(event, gesture, cancelDragPreview);
    const onTouchEnd = (event) => handleUberSwipeOpenTouchEnd(event, gesture, cancelDragPreview);

    document.addEventListener("touchstart", onTouchStart, { passive: true });
    document.addEventListener("touchmove", onTouchMove, { passive: true });
    document.addEventListener("touchend", onTouchEnd, { passive: true });
    document.addEventListener("touchcancel", cancelDragPreview, { passive: true });
  }
