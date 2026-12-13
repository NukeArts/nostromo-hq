  function renderActivityTimeline(payload, options = {}) {
    if (!payload || !els.timelineScroller || !els.timelineAxisTrack || !els.timelineLanesBody) {
      return;
    }

    const preserveScroll = options.preserveScroll !== false;
    const scroller = els.timelineScroller;

    renderTimelineSummaryStrip(payload.summary);

    const overviewPanel = els.tabPanels && els.tabPanels.overview;
    const overviewPanelHidden = Boolean(
      overviewPanel &&
      (overviewPanel.hidden ||
        (overviewPanel.classList && overviewPanel.classList.contains("hidden")))
    );
    const scrollerClientWidth =
      typeof scroller.clientWidth === "number" && Number.isFinite(scroller.clientWidth)
        ? scroller.clientWidth
        : 0;
    if (scrollerClientWidth <= 0 || overviewPanelHidden) {
      // Defer layout/scroll updates while Overview is hidden so display:none (scrollLeft=0, clientWidth=0)
      // never wipes saved history scrollLeft or writes a 1200px fallback track width on narrow viewports.
      state.timeline.needsRender = true;
      return;
    }

    state.timeline.needsRender = false;
    state.timeline.lastRenderedClientWidth = scrollerClientWidth;

    const prevScrollLeft =
      typeof scroller.scrollLeft === "number" && Number.isFinite(scroller.scrollLeft)
        ? scroller.scrollLeft
        : state.timeline.savedScrollLeft;

    const winStartMs = Date.parse(payload.window_start);
    const winEndMs = Date.parse(payload.window_end);
    const nowMs = Date.parse(payload.now);
    if (!Number.isFinite(winStartMs) || !Number.isFinite(winEndMs) || winEndMs <= winStartMs) {
      return;
    }

    const spanMs = winEndMs - winStartMs;
    const railW = getTimelineRailWidthPx();
    const trackWidthPx = computeTimelineTrackWidthPx();
    const totalCanvasWidthPx = railW + trackWidthPx;
    const pxPerMs = trackWidthPx / spanMs;
    const includeDateInTip = spanMs > 36 * 3600 * 1000;

    if (els.timelineCanvas && els.timelineCanvas.style) {
      els.timelineCanvas.style.width = `${totalCanvasWidthPx}px`;
    }
    if (els.timelineAxisTrack.style) {
      els.timelineAxisTrack.style.width = `${trackWidthPx}px`;
    }

    // 1. Compute ticks and gridlines
    const tickStepMs = chooseTimelineTickStepMs(spanMs, trackWidthPx);
    const tickOffsets = [];
    const firstTickMs = Math.ceil(winStartMs / tickStepMs) * tickStepMs;
    for (let t = firstTickMs; t <= winEndMs; t += tickStepMs) {
      const x = Math.round((t - winStartMs) * pxPerMs);
      if (x >= 0 && x <= trackWidthPx - 28) {
        tickOffsets.push({ ms: t, x, label: formatTimelineTickLabel(t, tickStepMs, spanMs) });
      }
    }

    const nowInWindow = Number.isFinite(nowMs) && nowMs >= winStartMs && nowMs <= winEndMs;
    const nowX = nowInWindow
      ? Math.max(0, Math.min(trackWidthPx - 2, Math.round((nowMs - winStartMs) * pxPerMs)))
      : null;

    const lanes = Array.isArray(payload.lanes) ? payload.lanes : [];
    const totalLanes = Math.max(2, lanes.length);
    const laneLiveMap = new Map();
    let anyLaneLive = false;
    lanes.forEach((lane) => {
      const spans = lane && Array.isArray(lane.spans) ? lane.spans : [];
      const hasLive = spans.some((sp) => Boolean(sp && sp.is_live));
      laneLiveMap.set(lane, hasLive);
      if (hasLive) {
        anyLaneLive = true;
      }
    });

    // Render axis row
    const axisFrag = document.createDocumentFragment();
    tickOffsets.forEach((tick) => {
      const tickEl = document.createElement("span");
      tickEl.className = "tl-axis-tick";
      tickEl.style.left = `${tick.x}px`;
      tickEl.textContent = tick.label;
      axisFrag.appendChild(tickEl);
    });
    if (nowX !== null) {
      const pip = document.createElement("span");
      pip.className = anyLaneLive ? "tl-now-pip is-live" : "tl-now-pip";
      pip.style.left = `${nowX}px`;
      pip.setAttribute("aria-hidden", "true");
      axisFrag.appendChild(pip);
    }
    els.timelineAxisTrack.replaceChildren(axisFrag);

    // Helper to add gridlines + Now hairline to any track cell
    const appendChromeToTrack = (trackEl, { isLive = false } = {}) => {
      tickOffsets.forEach((tick) => {
        const line = document.createElement("span");
        line.className = "tl-grid-line";
        line.style.left = `${tick.x}px`;
        line.setAttribute("aria-hidden", "true");
        trackEl.appendChild(line);
      });
      if (nowX !== null) {
        const nowLine = document.createElement("span");
        nowLine.className = isLive ? "tl-now-hairline is-live" : "tl-now-hairline";
        nowLine.style.left = `${nowX}px`;
        nowLine.setAttribute("aria-hidden", "true");
        trackEl.appendChild(nowLine);
      }
    };

    const lanesFrag = document.createDocumentFragment();

    // 2. Render System lane
    const sysRow = document.createElement("div");
    sysRow.className = "timeline-row timeline-row-system";
    const sysRail = document.createElement("div");
    sysRail.className = "timeline-rail-cell timeline-rail-label is-system";
    sysRail.textContent = "System";
    const sysTrack = document.createElement("div");
    sysTrack.className = "timeline-track-cell";
    sysTrack.style.width = `${trackWidthPx}px`;
    appendChromeToTrack(sysTrack, { isLive: anyLaneLive });

    const systemSpans = Array.isArray(payload.system_spans) ? payload.system_spans : [];
    systemSpans.forEach((seg) => {
      if (!seg) {
        return;
      }
      const sMs = Date.parse(seg.start);
      const eMs = Date.parse(seg.end);
      if (!Number.isFinite(sMs) || !Number.isFinite(eMs) || eMs <= sMs) {
        return;
      }
      const leftPx = Math.max(0, (sMs - winStartMs) * pxPerMs);
      const rawWidthPx = (eMs - sMs) * pxPerMs;
      const widthPx = Math.max(2, Math.min(trackWidthPx - leftPx, rawWidthPx));

      const segEl = document.createElement("div");
      const stateClass =
        seg.state === "busy_full"
          ? "is-busy-full"
          : seg.state === "busy_partial"
            ? "is-busy-partial"
            : "is-idle";
      segEl.className = `tl-sys-seg ${stateClass}`;
      segEl.setAttribute("tabindex", "0");
      segEl.setAttribute("data-system-state", seg.state || "idle");
      segEl.setAttribute("data-tooltip-compact", "true");
      segEl.style.left = `${leftPx.toFixed(1)}px`;
      segEl.style.width = `${widthPx.toFixed(1)}px`;

      const durText = formatTimelineDuration(seg.duration_sec);
      const startClock = formatTimelineClock(sMs, includeDateInTip);
      const endClock = formatTimelineClock(eMs, includeDateInTip);
      const tipText =
        seg.state === "idle"
          ? `System Idle · ${durText} (${startClock} – ${endClock})`
          : `System Active (${seg.active_crews}/${totalLanes}) · ${durText} (${startClock} – ${endClock})`;
      setCustomTooltip(segEl, tipText, tipText);
      sysTrack.appendChild(segEl);
    });

    sysRow.appendChild(sysRail);
    sysRow.appendChild(sysTrack);
    lanesFrag.appendChild(sysRow);

    // 3. Render Crew lanes
    let totalCrewSpans = 0;
    lanes.forEach((lane) => {
      if (!lane) {
        return;
      }
      const row = document.createElement("div");
      row.className = "timeline-row timeline-row-crew";
      row.setAttribute("data-crew-lane", lane.crew_id || "");

      const rail = document.createElement("div");
      rail.className = "timeline-rail-cell timeline-rail-label";
      rail.textContent = lane.crew_id || "Crew";

      const track = document.createElement("div");
      track.className = "timeline-track-cell";
      track.style.width = `${trackWidthPx}px`;
      appendChromeToTrack(track, { isLive: Boolean(laneLiveMap.get(lane)) });

      const spans = Array.isArray(lane.spans) ? lane.spans : [];
      spans.forEach((sp) => {
        if (!sp) {
          return;
        }
        const sMs = Date.parse(sp.start);
        const eMs = Date.parse(sp.end);
        if (!Number.isFinite(sMs) || !Number.isFinite(eMs) || eMs <= sMs) {
          return;
        }
        totalCrewSpans += 1;
        const leftPx = Math.max(0, (sMs - winStartMs) * pxPerMs);
        const rawWidthPx = (eMs - sMs) * pxPerMs;
        const widthPx = Math.max(
          TIMELINE_BAR_MIN_WIDTH_PX,
          Math.min(trackWidthPx - leftPx, rawWidthPx)
        );

        const isFailed = String(sp.outcome || "").toLowerCase() === "failed";
        const roleClass = resolveTimelineRoleClass(sp.role);
        const roleLabel = formatTimelineRoleLabel(sp.role);
        const ticketKey = typeof sp.ticket_key === "string" ? sp.ticket_key.trim() : "";

        const bar = document.createElement("button");
        bar.type = "button";
        bar.className = `tl-bar ${roleClass}`;
        if (isFailed) {
          bar.classList.add("is-failed");
        }
        if (sp.is_live) {
          bar.classList.add("is-live");
        }
        if (ticketKey) {
          bar.classList.add("is-clickable");
          bar.setAttribute("data-ticket-key", ticketKey);
        }
        bar.setAttribute("data-crew-id", sp.crew_id || lane.crew_id || "");
        bar.setAttribute("data-stage", sp.stage || "");
        bar.setAttribute("data-tooltip-compact", "true");
        bar.style.left = `${leftPx.toFixed(1)}px`;
        bar.style.width = `${widthPx.toFixed(1)}px`;

        if (widthPx >= TIMELINE_LABEL_MIN_WIDTH_PX && ticketKey) {
          const labelSpan = document.createElement("span");
          labelSpan.className = "tl-bar-label";
          labelSpan.textContent = ticketKey;
          bar.appendChild(labelSpan);
        }

        const startClock = formatTimelineClock(sMs, includeDateInTip);
        const endClock = sp.is_live ? "Now" : formatTimelineClock(eMs, includeDateInTip);
        const durText = formatTimelineDuration(sp.duration_sec);
        const line1 = `${sp.crew_id || lane.crew_id} · ${ticketKey || sp.stage} · ${roleLabel}${isFailed ? " (Failed)" : ""}`;
        const line2 = `${startClock} – ${endClock} (${durText})`;
        const tipLines = [line1, line2];
        if (
          typeof sp.cloud_seconds === "number" &&
          typeof sp.local_seconds === "number" &&
          sp.cloud_seconds + sp.local_seconds > 0
        ) {
          const totalC = sp.cloud_seconds + sp.local_seconds;
          const cloudP = Math.round((sp.cloud_seconds / totalC) * 100);
          const localP = 100 - cloudP;
          tipLines.push(
            `Cloud ${formatTimelineDuration(sp.cloud_seconds)} (${cloudP}%) · Local ${formatTimelineDuration(sp.local_seconds)} (${localP}%)`
          );
        } else if (sp.project) {
          tipLines.push(`${sp.project} · ${sp.stage}`);
        }
        const tipText = tipLines.slice(0, 3).join("\n");
        const ariaLabel = ticketKey
          ? `${line1}, ${line2} — open in Boss tab`
          : `${line1}, ${line2}`;
        setCustomTooltip(bar, tipText, ariaLabel);

        if (ticketKey) {
          bar.addEventListener("click", (event) => {
            if (state.timeline.dragMoved) {
              if (event && typeof event.preventDefault === "function") {
                event.preventDefault();
              }
              return;
            }
            if (typeof hideDarkTooltip === "function") {
              hideDarkTooltip();
            }
            if (typeof navigateToTicketKey === "function") {
              void navigateToTicketKey(ticketKey);
            }
          });
        }

        track.appendChild(bar);
      });

      row.appendChild(rail);
      row.appendChild(track);
      lanesFrag.appendChild(row);
    });

    els.timelineLanesBody.replaceChildren(lanesFrag);
    scroller.classList.toggle("has-many-lanes", lanes.length > 4);

    if (els.timelineEmptyOverlay) {
      els.timelineEmptyOverlay.classList.toggle("hidden", totalCrewSpans > 0);
    }

    // 4. Preserve scroll position across polls (never snap back to live when viewing history)
    const maxScroll = Math.max(0, totalCanvasWidthPx - (scroller.clientWidth || 0));
    state.timeline.programmaticScroll = true;
    try {
      if (typeof options.targetScrollLeft === "number" && Number.isFinite(options.targetScrollLeft)) {
        const clamped = Math.max(0, Math.min(maxScroll, options.targetScrollLeft));
        scroller.scrollLeft = clamped;
        state.timeline.savedScrollLeft = clamped;
      } else if (state.timeline.pinnedToLive) {
        const rightEdge = state.timeline.zoom > 1 ? maxScroll : 0;
        scroller.scrollLeft = rightEdge;
        state.timeline.savedScrollLeft = rightEdge;
      } else if (preserveScroll) {
        const clamped = Math.max(0, Math.min(maxScroll, prevScrollLeft));
        scroller.scrollLeft = clamped;
        state.timeline.savedScrollLeft = clamped;
      }
    } finally {
      state.timeline.programmaticScroll = false;
    }
    updateTimelineNowButtonState();
  }

  function applyTimelineZoom(nextZoom, anchorViewportX = null) {
    if (!els.timelineScroller) {
      return;
    }
    const clampedZoom = Math.max(
      TIMELINE_MIN_ZOOM,
      Math.min(TIMELINE_MAX_ZOOM, Number(nextZoom.toFixed(3)))
    );
    if (Math.abs(clampedZoom - state.timeline.zoom) < 0.001) {
      return;
    }
    const scroller = els.timelineScroller;
    const railW = getTimelineRailWidthPx();
    const clientW = scroller.clientWidth || 1200;
    const oldTrackW = computeTimelineTrackWidthPx();
    const oldScrollLeft = scroller.scrollLeft || 0;

    // Anchor around cursor or viewport center unless pinned to live edge
    let targetScrollLeft;
    if (state.timeline.pinnedToLive && anchorViewportX === null) {
      state.timeline.zoom = clampedZoom;
      const newTrackW = computeTimelineTrackWidthPx();
      targetScrollLeft = clampedZoom > 1 ? Math.max(0, railW + newTrackW - clientW) : 0;
    } else {
      const visibleTrackW = Math.max(1, clientW - railW);
      const anchorInTrackViewport =
        anchorViewportX !== null
          ? Math.max(0, Math.min(visibleTrackW, anchorViewportX - railW))
          : visibleTrackW / 2;
      const ratio = Math.max(
        0,
        Math.min(1, (oldScrollLeft + anchorInTrackViewport) / Math.max(1, oldTrackW))
      );
      state.timeline.zoom = clampedZoom;
      const newTrackW = computeTimelineTrackWidthPx();
      targetScrollLeft = Math.round(ratio * newTrackW - anchorInTrackViewport);
      const newMaxScroll = Math.max(0, railW + newTrackW - clientW);
      if (clampedZoom <= 1.01) {
        targetScrollLeft = 0;
        state.timeline.pinnedToLive = true;
      } else {
        targetScrollLeft = Math.max(0, Math.min(newMaxScroll, targetScrollLeft));
        state.timeline.pinnedToLive = newMaxScroll - targetScrollLeft <= 16;
      }
    }

    syncTimelineRangeButtons();
    if (state.timeline.data) {
      renderActivityTimeline(state.timeline.data, { targetScrollLeft });
    }
  }

  async function fetchTimeline(options = {}) {
    if (!els.overviewTimeline) {
      return;
    }
    const seq = ++state.timeline.fetchSeq;
    const hours = state.timeline.rangeHours;
    try {
      const response = await fetch(`/api/timeline?hours=${encodeURIComponent(String(hours))}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error(`Timeline request failed with HTTP ${response.status}`);
      }
      const data = await response.json();
      if (seq !== state.timeline.fetchSeq) {
        return;
      }
      state.timeline.data = data;
      setNotice(els.timelineNotice, null);
      renderActivityTimeline(data, { preserveScroll: options.preserveScroll !== false });
    } catch (err) {
      if (seq !== state.timeline.fetchSeq) {
        return;
      }
      const message = err instanceof Error ? err.message : "Failed to load activity timeline";
      setNotice(els.timelineNotice, message, true);
    }
  }

  function bindTimelineEvents() {
    if (!els.overviewTimeline) {
      return;
    }
    syncTimelineRangeButtons();

    if (Array.isArray(els.timelineRangeButtons)) {
      els.timelineRangeButtons.forEach((btn) => {
        if (!btn) {
          return;
        }
        btn.addEventListener("click", () => {
          const nextHours = Number(btn.dataset && btn.dataset.timelineHours);
          if (!Number.isFinite(nextHours) || nextHours < 1 || nextHours > 168) {
            return;
          }
          const wasZoomed = Math.abs((state.timeline.zoom || 1) - 1) > 0.001;
          const sameRange = state.timeline.rangeHours === nextHours;
          state.timeline.rangeHours = nextHours;
          state.timeline.zoom = 1;
          state.timeline.pinnedToLive = true;
          syncTimelineRangeButtons();
          if (wasZoomed && sameRange && state.timeline.data) {
            renderActivityTimeline(state.timeline.data, { preserveScroll: false });
          }
          void fetchTimeline({ preserveScroll: false });
        });
      });
    }

    if (els.timelineZoomIn) {
      els.timelineZoomIn.addEventListener("click", () => {
        applyTimelineZoom(state.timeline.zoom * TIMELINE_ZOOM_STEP);
      });
    }

    if (els.timelineZoomOut) {
      els.timelineZoomOut.addEventListener("click", () => {
        applyTimelineZoom(state.timeline.zoom / TIMELINE_ZOOM_STEP);
      });
    }

    if (els.timelineSnapNow) {
      els.timelineSnapNow.addEventListener("click", () => {
        state.timeline.pinnedToLive = true;
        if (els.timelineScroller) {
          const maxScroll = getTimelineMaxScrollLeft();
          state.timeline.programmaticScroll = true;
          try {
            els.timelineScroller.scrollLeft = state.timeline.zoom > 1 ? maxScroll : 0;
            state.timeline.savedScrollLeft = els.timelineScroller.scrollLeft;
          } finally {
            state.timeline.programmaticScroll = false;
          }
        }
        updateTimelineNowButtonState();
        void fetchTimeline({ silent: true, preserveScroll: false });
      });
    }

    if (els.timelineScroller) {
      const scroller = els.timelineScroller;

      const syncScrollHistoryState = () => {
        if (!(typeof scroller.clientWidth === "number" && scroller.clientWidth > 0)) {
          return;
        }
        const currentLeft = scroller.scrollLeft || 0;
        const maxScroll = getTimelineMaxScrollLeft();
        state.timeline.savedScrollLeft = currentLeft;
        if (maxScroll > 4) {
          state.timeline.pinnedToLive = maxScroll - currentLeft <= 16;
        } else {
          state.timeline.pinnedToLive = true;
        }
        updateTimelineNowButtonState();
      };

      scroller.addEventListener("scroll", () => {
        if (state.timeline.programmaticScroll) {
          return;
        }
        syncScrollHistoryState();
      });

      scroller.addEventListener(
        "wheel",
        (event) => {
          if (!event) {
            return;
          }
          if (event.ctrlKey || event.metaKey) {
            if (typeof event.preventDefault === "function") {
              event.preventDefault();
            }
            const factor = event.deltaY < 0 ? 1.25 : 1 / 1.25;
            let anchorX = null;
            if (typeof scroller.getBoundingClientRect === "function" && typeof event.clientX === "number") {
              const rect = scroller.getBoundingClientRect();
              anchorX = event.clientX - rect.left;
            }
            applyTimelineZoom(state.timeline.zoom * factor, anchorX);
            return;
          }
          if (event.shiftKey && Math.abs(event.deltaY || 0) > 0) {
            if (typeof event.preventDefault === "function") {
              event.preventDefault();
            }
            const maxScroll = getTimelineMaxScrollLeft();
            scroller.scrollLeft = Math.max(
              0,
              Math.min(maxScroll, (scroller.scrollLeft || 0) + event.deltaY)
            );
            syncScrollHistoryState();
          }
        },
        { passive: false }
      );

      scroller.addEventListener("mousedown", (event) => {
        if (!event || event.button !== 0) {
          return;
        }
        state.timeline.isDragging = true;
        state.timeline.dragMoved = false;
        state.timeline.dragStartX = event.clientX || 0;
        state.timeline.dragStartScrollLeft = scroller.scrollLeft || 0;
        scroller.classList.add("is-dragging");
      });

      const handleMouseMove = (event) => {
        if (!state.timeline.isDragging || !event) {
          return;
        }
        const dx = (event.clientX || 0) - state.timeline.dragStartX;
        if (Math.abs(dx) >= 5) {
          state.timeline.dragMoved = true;
        }
        if (state.timeline.dragMoved) {
          const maxScroll = getTimelineMaxScrollLeft();
          scroller.scrollLeft = Math.max(
            0,
            Math.min(maxScroll, state.timeline.dragStartScrollLeft - dx)
          );
          syncScrollHistoryState();
        }
      };

      const finishDrag = () => {
        if (!state.timeline.isDragging) {
          return;
        }
        state.timeline.isDragging = false;
        scroller.classList.remove("is-dragging");
        if (state.timeline.dragMoved) {
          window.setTimeout(() => {
            state.timeline.dragMoved = false;
          }, 0);
        }
      };

      if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
        window.addEventListener("mousemove", handleMouseMove);
        window.addEventListener("mouseup", finishDrag);
        window.addEventListener("resize", () => {
          if (state.timeline.data) {
            renderActivityTimeline(state.timeline.data, { preserveScroll: true });
          }
        });
      }
    }
  }

  /* ========================================================================
     Project Design Studio Wizard (TKT-0055)
     ======================================================================== */

  const DS_MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
  const DS_ALLOWED_UPLOAD_MIMES = new Set(["image/png", "image/jpeg", "image/webp"]);
  const DS_ALLOWED_UPLOAD_EXTS = /\.(png|jpe?g|webp)$/i;

  const DS_PRAGMATIC_SWATCHES = {
    dark: [
      { label: "Canvas", hex: "#0B1017" },
      { label: "Panel", hex: "#121A24" },
      { label: "Ink", hex: "#EEF3F9" },
      { label: "Accent", hex: "#1763B0" },
    ],
    light: [
      { label: "Canvas", hex: "#F5F7FB" },
      { label: "Panel", hex: "#FFFFFF" },
      { label: "Ink", hex: "#0F172A" },
      { label: "Accent", hex: "#1D5FA7" },
    ],
  };

  const DS_MOOD_PRESETS = [
    {
      id: "crisp-light-editorial",
      title: "Crisp Light Editorial",
      note: "Airy off-white surfaces, sharp serif headlines, terracotta accent.",
      defaultTheme: "light",
      paletteHexes: ["#FAFAF8", "#FFFFFF", "#171717", "#B84A27"],
      typography: "Newsreader / Inter (sharp serif headlines, clean sans body)",
      moodSummary:
        "Airy off-white editorial surface with high-contrast ink and warm vermilion accent.",
      styleRules: [
        "Generous whitespace with crisp 1px hairlines and minimal drop shadows",
        "Reserve terracotta accent strictly for primary actions and active indicators",
        "Use editorial serif for display headings and 15px readable sans for body copy",
        "Keep WCAG AA >= 4.5:1 contrast across all text, badges, and controls",
      ],
    },
    {
      id: "warm-club-brand-shop",
      title: "Warm Club / Brand Shop",
      note: "Tactile cream parchment, deep espresso ink, heritage forest green.",
      defaultTheme: "light",
      paletteHexes: ["#F7F2EA", "#FFFDF9", "#1E1915", "#1F5E4B"],
      typography: "Fraunces / Plus Jakarta Sans (warm expressive serif + geometric sans)",
      moodSummary:
        "Tactile cream parchment surfaces paired with deep espresso ink and forest green.",
      styleRules: [
        "Lead with warm cream canvas and soft paper cards with subtle warm borders",
        "Pair deep forest green primary CTAs with quiet cream secondary controls",
        "Keep card corners gently rounded (10px panel / 6px controls) and never crowded",
        "Ensure crisp >= 4.5:1 contrast for body copy and muted captions",
      ],
    },
    {
      id: "bold-industrial",
      title: "Bold Industrial",
      note: "Utilitarian graphite chassis, tabular mono, safety orange focal cues.",
      defaultTheme: "dark",
      paletteHexes: ["#111315", "#1A1E22", "#F2F4F7", "#E86A17"],
      typography: "Space Grotesk / JetBrains Mono (technical neo-grotesk + monospace)",
      moodSummary:
        "Utilitarian graphite chassis with high-visibility safety orange focal accents.",
      styleRules: [
        "Structure layouts with disciplined grid lines and tabular monospace numerals",
        "Keep radii tight and machined (6px panels, 4px controls) with uniform strokes",
        "Limit high-visibility orange strictly to one primary CTA and active focus state",
        "Maintain clear luminance separation between canvas, cards, and interactive borders",
      ],
    },
    {
      id: "minimal-consumer-app",
      title: "Minimal Consumer App",
      note: "Calm neutral cards, quiet chrome, single confident cobalt CTA.",
      defaultTheme: "light",
      paletteHexes: ["#F6F8FB", "#FFFFFF", "#111827", "#2563EB"],
      typography: "Inter / Inter (clean humanist sans with clear weight hierarchy)",
      moodSummary:
        "Calm, focused consumer interface with bright neutral cards and confident blue accent.",
      styleRules: [
        "Surface only 3-5 highest-signal actions per screen using progressive disclosure",
        "Use soft neutral elevation and subtle borders instead of heavy visual chrome",
        "Keep interactive tap targets >= 36px with obvious hover and keyboard focus rings",
        "Use a single cobalt accent for primary actions and keep secondary buttons quiet",
      ],
    },
    {
      id: "playful-retro",
      title: "Playful / Retro",
      note: "Sunlit cream canvas, crisp ink outlines, punchy berry accent.",
      defaultTheme: "light",
      paletteHexes: ["#FFF9EC", "#FFFFFF", "#1E1B2E", "#D9386B"],
      typography: "Outfit / DM Sans (friendly geometric display + crisp body sans)",
      moodSummary:
        "Cheerful sunlit cream canvas with bold ink outlines and punchy berry accents.",
      styleRules: [
        "Use tactile crisp borders and subtle offset depth without cluttering readability",
        "Balance playful berry highlights with calm neutral reading surfaces",
        "Keep badge counts disciplined (<= 3 chips per card) with matching rounded corners",
        "Preserve WCAG AA >= 4.5:1 contrast on all buttons, pills, and form inputs",
      ],
    },
    {
      id: "dark-studio",
      title: "Dark Studio",
      note: "Deep obsidian creative canvas, slate elevation, electric iris accent.",
      defaultTheme: "dark",
      paletteHexes: ["#0D0F14", "#161A22", "#F1F5F9", "#7C6AF6"],
      typography: "Sora / Inter (refined modern sans with crisp low-glare dark hierarchy)",
      moodSummary:
        "Deep obsidian studio canvas with subtle slate elevation and electric iris accent.",
      styleRules: [
        "Layer obsidian canvas, charcoal panels, and fine borders to avoid muddy dark surfaces",
        "Use iris violet sparingly for primary CTA and active highlights",
        "Keep primary text crisp off-white (#F1F5F9) and secondary text >= 4.5:1 readable",
        "Keep all dialogs viewport-bounded with clean internal scroll and zero overflow",
      ],
    },
  ];

  function getDesignPresetById(id) {
    for (const preset of DS_MOOD_PRESETS) {
      if (preset.id === id) {
        return preset;
      }
    }
    return DS_MOOD_PRESETS[DS_MOOD_PRESETS.length - 1];
  }

  function formatDesignModeLabel(mode, defaultTheme) {
    const normalizedMode = String(mode || "pragmatic").toLowerCase();
    const normalizedTheme = String(defaultTheme || "dark").toLowerCase() === "light" ? "Light" : "Dark";
    if (normalizedMode === "custom") {
      return `Custom · ${normalizedTheme}`;
    }
    return `Pragmatic · ${normalizedTheme}`;
  }

  function applyDesignModeChip(chipEl, mode, defaultTheme) {
    if (!chipEl) {
      return;
    }
    const normalizedMode = String(mode || "pragmatic").toLowerCase();
    const normalizedTheme = String(defaultTheme || "dark").toLowerCase() === "light" ? "light" : "dark";
    chipEl.textContent = formatDesignModeLabel(normalizedMode, normalizedTheme);
    chipEl.className = "ds-mode-chip";
    if (normalizedMode === "custom") {
      chipEl.classList.add("is-custom");
    } else if (normalizedTheme === "light") {
      chipEl.classList.add("is-pragmatic-light");
    } else {
      chipEl.classList.add("is-pragmatic");
    }
  }

  function findDesignDirectChildByClass(parent, className) {
    if (!parent || !parent.children) {
      return null;
    }
    const children = Array.from(parent.children);
    for (const child of children) {
      if (child && child.classList && child.classList.contains(className)) {
        return child;
      }
    }
    return null;
  }

  function findWorkspaceProjectRecord(projectName) {
    const projects =
      state.latestWorkspaces && Array.isArray(state.latestWorkspaces.projects)
        ? state.latestWorkspaces.projects
        : [];
    for (const proj of projects) {
      if (proj && proj.name === projectName) {
        return proj;
      }
    }
    return null;
  }

