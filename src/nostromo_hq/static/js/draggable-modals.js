  const DRAGGABLE_MODAL_CONFIGS = [
    { dialogSelector: "#project-overview-modal", headerSelector: ".project-modal-header", closeSelector: "#project-modal-close" },
    { dialogSelector: "#archived-projects-modal", headerSelector: ".project-modal-header", closeSelector: "#archived-projects-close" },
    { dialogSelector: "#metrics-report-modal", headerSelector: ".project-modal-header", closeSelector: "#metrics-report-close" },
    { dialogSelector: "#sec-audit-modal", headerSelector: ".project-modal-header", closeSelector: "#sec-audit-close" },
    { dialogSelector: "#ref-audit-modal", headerSelector: ".project-modal-header", closeSelector: "#ref-audit-close" },
    { dialogSelector: "#dependencies-modal", headerSelector: ".project-modal-header", closeSelector: "#deps-modal-close" },
    { dialogSelector: "#usage-quotas-modal", headerSelector: ".project-modal-header", closeSelector: "#uq-modal-close" },
    { dialogSelector: "#info-guide-modal", headerSelector: ".project-modal-header", closeSelector: "#ig-modal-close" },
    { dialogSelector: "#boss-dialogue-modal", headerSelector: ".boss-dialogue-modal-header", closeSelector: "#boss-dialogue-modal-close" },
    { dialogSelector: "#board-screenshot-lightbox .board-lightbox-dialog", headerSelector: ".board-lightbox-header", closeSelector: "#board-lightbox-close" },
  ];

  const MODAL_RESIZE_DIRECTIONS = ["n", "s", "e", "w", "ne", "nw", "se", "sw"];

  function _isDesktopModalViewport() {
    return (Number(window.innerWidth) || 0) > 640;
  }

  function _isModalInteractiveTarget(target) {
    if (!target || typeof target.closest !== "function") return false;
    return Boolean(
      target.closest("button, a, input, select, textarea, [role='button'], .modal-resize-handle")
    );
  }

  function _makeWindowMaxSvg(isMaximized) {
    const svg = document.createElementNS ? document.createElementNS(SVG_NS, "svg") : null;
    if (!svg) return null;
    svg.setAttribute("width", "14");
    svg.setAttribute("height", "14");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("fill", "none");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("stroke", "currentColor");
    path.setAttribute("stroke-width", "1.5");
    path.setAttribute("stroke-linecap", "round");
    path.setAttribute("stroke-linejoin", "round");
    path.setAttribute(
      "d",
      isMaximized
        ? "M6 2.5H13.5V10M2.5 6H10V13.5H2.5Z"
        : "M2.5 6V2.5H6M10 2.5H13.5V6M13.5 10V13.5H10M6 13.5H2.5V10"
    );
    svg.appendChild(path);
    return svg;
  }

  function _updateModalMaxButtonVisual(btn, isMaximized) {
    if (!btn) return;
    btn.setAttribute("aria-label", isMaximized ? "Restore window size" : "Maximize window");
    btn.setAttribute(
      "data-tooltip",
      isMaximized
        ? "Restore window size (or double-click header)"
        : "Maximize window (or double-click header)"
    );
    btn.setAttribute("aria-pressed", isMaximized ? "true" : "false");
    clearNode(btn);
    const svg = _makeWindowMaxSvg(isMaximized);
    if (svg) btn.appendChild(svg);
    else btn.textContent = isMaximized ? "❐" : "⤢";
  }

  function _applyFloatingModalGeometry(dialog, rect) {
    dialog.classList.add("is-window-floating");
    dialog.style.left = `${Math.round(rect.left)}px`;
    dialog.style.top = `${Math.round(rect.top)}px`;
    dialog.style.width = `${Math.round(rect.width)}px`;
    dialog.style.height = `${Math.round(rect.height)}px`;
  }

  function _clampFloatingDialogToViewport(dialog) {
    if (!dialog) return;
    if (!_isDesktopModalViewport()) {
      dialog.classList.remove("is-window-dragging", "is-window-resizing");
      return;
    }
    if (
      !dialog.classList.contains("is-window-floating") ||
      typeof dialog.getBoundingClientRect !== "function"
    ) {
      return;
    }
    const rect = dialog.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) return;
    const vw = Number(window.innerWidth) || 1280;
    const vh = Number(window.innerHeight) || 720;
    const minW = Math.min(360, Math.max(240, vw - 24));
    const minH = Math.min(260, Math.max(200, vh - 24));
    const width = Math.min(Math.max(rect.width, minW), vw - 16);
    const height = Math.min(Math.max(rect.height, minH), vh - 16);
    const maxLeft = Math.max(8, vw - width - 8);
    _applyFloatingModalGeometry(dialog, {
      left: Math.min(Math.max(rect.left, 8), maxLeft),
      top: Math.min(Math.max(rect.top, 8), Math.max(8, vh - Math.min(height, 120))),
      width,
      height,
    });
  }

  function _toggleDialogMaximize(dialog, maxBtn) {
    if (!dialog || !_isDesktopModalViewport()) return;
    const nextMax = !dialog.classList.contains("is-window-maximized");
    if (nextMax) {
      dialog.classList.add("is-window-maximized");
    } else {
      dialog.classList.remove("is-window-maximized");
      _clampFloatingDialogToViewport(dialog);
    }
    _updateModalMaxButtonVisual(maxBtn, nextMax);
  }

  function attachModalDragBehavior(dialog, header) {
    header.addEventListener("pointerdown", (event) => {
      if (
        !event ||
        event.button !== 0 ||
        !_isDesktopModalViewport() ||
        dialog.classList.contains("is-window-maximized") ||
        _isModalInteractiveTarget(event.target)
      ) {
        return;
      }
      const startX = event.clientX;
      const startY = event.clientY;
      const startRect = dialog.getBoundingClientRect();
      let moved = false;

      const onPointerMove = (moveEvent) => {
        const dx = moveEvent.clientX - startX;
        const dy = moveEvent.clientY - startY;
        if (!moved && Math.abs(dx) < 3 && Math.abs(dy) < 3) return;
        if (!moved) {
          moved = true;
          dialog.classList.add("is-window-dragging");
          if (document.body) document.body.classList.add("is-modal-window-interacting");
        }
        const vw = Number(window.innerWidth) || 1280;
        const vh = Number(window.innerHeight) || 720;
        _applyFloatingModalGeometry(dialog, {
          left: Math.min(Math.max(startRect.left + dx, 96 - startRect.width), vw - 96),
          top: Math.min(Math.max(startRect.top + dy, 8), Math.max(8, vh - 52)),
          width: startRect.width,
          height: startRect.height,
        });
      };

      const finishDrag = () => {
        window.removeEventListener("pointermove", onPointerMove);
        window.removeEventListener("pointerup", finishDrag);
        window.removeEventListener("pointercancel", finishDrag);
        dialog.classList.remove("is-window-dragging");
        if (document.body) document.body.classList.remove("is-modal-window-interacting");
        if (moved) lastModalWindowInteractAt = Date.now();
      };

      window.addEventListener("pointermove", onPointerMove);
      window.addEventListener("pointerup", finishDrag);
      window.addEventListener("pointercancel", finishDrag);
    });
  }

  function _computeResizedModalRect(dir, startRect, dx, dy) {
    const vw = Number(window.innerWidth) || 1280;
    const vh = Number(window.innerHeight) || 720;
    const margin = 8;
    const minW = Math.min(360, Math.max(240, vw - 24));
    const minH = Math.min(260, Math.max(200, vh - 24));
    let { left, top, width, height } = startRect;
    if (dir.includes("e")) {
      const maxW = Math.max(minW, vw - margin - startRect.left);
      width = Math.min(Math.max(startRect.width + dx, minW), maxW);
    }
    if (dir.includes("s")) {
      const maxH = Math.max(minH, vh - margin - startRect.top);
      height = Math.min(Math.max(startRect.height + dy, minH), maxH);
    }
    if (dir.includes("w")) {
      const rightEdge = startRect.left + startRect.width;
      left = Math.min(Math.max(startRect.left + dx, margin), rightEdge - minW);
      width = rightEdge - left;
    }
    if (dir.includes("n")) {
      const bottomEdge = startRect.top + startRect.height;
      top = Math.min(Math.max(startRect.top + dy, margin), bottomEdge - minH);
      height = bottomEdge - top;
    }
    return { left, top, width, height };
  }

  function attachModalResizeBehavior(dialog) {
    for (const dir of MODAL_RESIZE_DIRECTIONS) {
      const handle = el("div", `modal-resize-handle modal-resize-${dir}`);
      handle.setAttribute("data-resize-dir", dir);
      handle.setAttribute("aria-hidden", "true");
      handle.addEventListener("pointerdown", (event) => {
        if (
          !event ||
          event.button !== 0 ||
          !_isDesktopModalViewport() ||
          dialog.classList.contains("is-window-maximized")
        ) {
          return;
        }
        if (typeof event.preventDefault === "function") event.preventDefault();
        if (typeof event.stopPropagation === "function") event.stopPropagation();

        const startX = event.clientX;
        const startY = event.clientY;
        const startRect = dialog.getBoundingClientRect();
        let moved = false;
        dialog.classList.add("is-window-resizing");
        if (document.body) document.body.classList.add("is-modal-window-interacting");

        const onPointerMove = (moveEvent) => {
          const dx = moveEvent.clientX - startX;
          const dy = moveEvent.clientY - startY;
          if (!moved && Math.abs(dx) < 2 && Math.abs(dy) < 2) return;
          moved = true;
          _applyFloatingModalGeometry(dialog, _computeResizedModalRect(dir, startRect, dx, dy));
        };

        const finishResize = () => {
          window.removeEventListener("pointermove", onPointerMove);
          window.removeEventListener("pointerup", finishResize);
          window.removeEventListener("pointercancel", finishResize);
          dialog.classList.remove("is-window-resizing");
          if (document.body) document.body.classList.remove("is-modal-window-interacting");
          if (moved) lastModalWindowInteractAt = Date.now();
        };

        window.addEventListener("pointermove", onPointerMove);
        window.addEventListener("pointerup", finishResize);
        window.addEventListener("pointercancel", finishResize);
      });
      dialog.appendChild(handle);
    }
  }

  function initDraggableResizableModals() {
    if (
      modalWindowsInitialized ||
      typeof window === "undefined" ||
      typeof document === "undefined" ||
      typeof document.querySelector !== "function" ||
      typeof window.addEventListener !== "function"
    ) {
      return;
    }

    const managedDialogs = [];
    for (const cfg of DRAGGABLE_MODAL_CONFIGS) {
      const dialog = document.querySelector(cfg.dialogSelector);
      if (
        !dialog ||
        typeof dialog.querySelector !== "function" ||
        typeof dialog.getBoundingClientRect !== "function" ||
        typeof dialog.appendChild !== "function"
      ) {
        continue;
      }
      const header = dialog.querySelector(cfg.headerSelector);
      if (!header || typeof header.addEventListener !== "function") continue;

      header.classList.add("is-window-draggable");
      managedDialogs.push(dialog);

      let maxBtn = null;
      const closeBtn = dialog.querySelector(cfg.closeSelector);
      if (closeBtn && closeBtn.parentNode && typeof closeBtn.parentNode.insertBefore === "function") {
        maxBtn = el("button", "btn-icon-ghost modal-window-max-btn");
        maxBtn.type = "button";
        _updateModalMaxButtonVisual(maxBtn, false);
        maxBtn.addEventListener("click", (event) => {
          if (event && typeof event.stopPropagation === "function") event.stopPropagation();
          _toggleDialogMaximize(dialog, maxBtn);
        });
        closeBtn.parentNode.insertBefore(maxBtn, closeBtn);
      }

      header.addEventListener("dblclick", (event) => {
        if (!_isDesktopModalViewport() || _isModalInteractiveTarget(event && event.target)) return;
        _toggleDialogMaximize(dialog, maxBtn);
      });

      attachModalDragBehavior(dialog, header);
      attachModalResizeBehavior(dialog);
    }

    if (managedDialogs.length > 0) {
      if (typeof document.addEventListener === "function") {
        document.addEventListener(
          "click",
          (event) => {
            if (Date.now() - lastModalWindowInteractAt > 200) return;
            const t = event && event.target;
            if (
              t &&
              t.classList &&
              (t.classList.contains("project-modal-backdrop") ||
                t.classList.contains("boss-dialogue-modal-backdrop") ||
                t.classList.contains("board-lightbox-backdrop"))
            ) {
              if (typeof event.stopPropagation === "function") event.stopPropagation();
              if (typeof event.preventDefault === "function") event.preventDefault();
            }
          },
          true
        );
      }
      window.addEventListener("resize", () => {
        for (const dialog of managedDialogs) _clampFloatingDialogToViewport(dialog);
      });
    }

    modalWindowsInitialized = true;
  }
