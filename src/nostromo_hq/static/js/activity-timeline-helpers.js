  /* ========================================================================
     Compact ManicTime-Style Overview Activity Timeline (TKT-0072)
     ======================================================================== */

  const TIMELINE_MIN_ZOOM = 1;
  const TIMELINE_MAX_ZOOM = 24;
  const TIMELINE_ZOOM_STEP = 1.5;
  const TIMELINE_LABEL_MIN_WIDTH_PX = 58;
  const TIMELINE_BAR_MIN_WIDTH_PX = 4;
  const TIMELINE_RAIL_WIDTH_DESKTOP = 76;
  const TIMELINE_RAIL_WIDTH_MOBILE = 64;
  const TIMELINE_MONTH_NAMES = [
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
  ];
  const TIMELINE_ROLE_LABELS = {
    boss: "Boss",
    "ui-designer": "Design",
    dev: "Dev",
    qa: "QA",
    "ui-grader": "UI-Grader",
    "security-auditor": "Security Auditor",
    "refactor-auditor": "Refactor Auditor",
  };

  function getTimelineRailWidthPx() {
    if (typeof window !== "undefined" && typeof window.innerWidth === "number" && window.innerWidth <= 720) {
      return TIMELINE_RAIL_WIDTH_MOBILE;
    }
    return TIMELINE_RAIL_WIDTH_DESKTOP;
  }

  function formatTimelineDuration(seconds) {
    if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds < 0) {
      return "0m";
    }
    const whole = Math.round(seconds);
    if (whole < 60) {
      return `${whole}s`;
    }
    const totalMinutes = Math.floor(whole / 60);
    if (totalMinutes < 60) {
      return `${totalMinutes}m`;
    }
    const hours = Math.floor(totalMinutes / 60);
    const remMins = totalMinutes % 60;
    if (hours < 24) {
      return remMins > 0 ? `${hours}h ${remMins}m` : `${hours}h`;
    }
    const days = Math.floor(hours / 24);
    const remHours = hours % 24;
    return remHours > 0 ? `${days}d ${remHours}h` : `${days}d`;
  }

  function formatTimelineBytes(bytes) {
    if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes < 0) {
      return "0 B";
    }
    if (bytes < 1024) {
      return `${Math.round(bytes)} B`;
    }
    const kib = bytes / 1024;
    if (kib < 1024) {
      return `${kib >= 100 ? Math.round(kib) : kib.toFixed(1)} KiB`;
    }
    const mib = kib / 1024;
    if (mib < 1024) {
      return `${mib >= 100 ? Math.round(mib) : mib.toFixed(1)} MiB`;
    }
    const gib = mib / 1024;
    return `${gib >= 100 ? Math.round(gib) : gib.toFixed(2)} GiB`;
  }

  function formatTimelineTokens(count) {
    if (typeof count !== "number" || !Number.isFinite(count) || count <= 0) {
      return "0";
    }
    if (count >= 1000000) {
      return `${(count / 1000000).toFixed(1)}M`;
    }
    if (count >= 1000) {
      return `${(count / 1000).toFixed(1)}k`;
    }
    return String(Math.round(count));
  }

  function formatTimelineClock(ms, includeDate = false) {
    const dt = new Date(ms);
    if (Number.isNaN(dt.getTime())) {
      return "—";
    }
    const hh = String(dt.getHours()).padStart(2, "0");
    const mm = String(dt.getMinutes()).padStart(2, "0");
    if (!includeDate) {
      return `${hh}:${mm}`;
    }
    const mon = TIMELINE_MONTH_NAMES[dt.getMonth()] || "";
    return `${mon} ${dt.getDate()} ${hh}:${mm}`;
  }

  function formatTimelineTickLabel(ms, stepMs, spanMs) {
    const dt = new Date(ms);
    if (Number.isNaN(dt.getTime())) {
      return "";
    }
    const mon = TIMELINE_MONTH_NAMES[dt.getMonth()] || "";
    const hh = String(dt.getHours()).padStart(2, "0");
    const mm = String(dt.getMinutes()).padStart(2, "0");
    if (spanMs > 36 * 3600 * 1000 && stepMs >= 12 * 3600 * 1000) {
      return `${mon} ${dt.getDate()}`;
    }
    if (spanMs > 36 * 3600 * 1000 && dt.getHours() === 0 && dt.getMinutes() === 0) {
      return `${mon} ${dt.getDate()}`;
    }
    return `${hh}:${mm}`;
  }

  function resolveTimelineRoleClass(role) {
    const normalized = String(role || "").trim().toLowerCase();
    if (normalized === "boss") {
      return "tl-role-boss";
    }
    if (normalized === "ui-designer" || normalized === "design") {
      return "tl-role-design";
    }
    if (normalized === "qa") {
      return "tl-role-qa";
    }
    if (normalized === "ui-grader" || normalized === "grader") {
      return "tl-role-grader";
    }
    if (normalized === "refactor-auditor" || normalized === "refactor-audit") {
      return "tl-role-refactor";
    }
    return "tl-role-dev";
  }

  function formatTimelineRoleLabel(role) {
    const normalized = String(role || "").trim().toLowerCase();
    return TIMELINE_ROLE_LABELS[normalized] || (normalized ? normalized.toUpperCase() : "Dev");
  }

  function chooseTimelineTickStepMs(spanMs, trackWidthPx) {
    const targetTicks = Math.max(3, Math.floor(trackWidthPx / 110));
    const rawStepMs = spanMs / targetTicks;
    const candidates = [
      5 * 60 * 1000,
      10 * 60 * 1000,
      15 * 60 * 1000,
      30 * 60 * 1000,
      60 * 60 * 1000,
      2 * 60 * 60 * 1000,
      3 * 60 * 60 * 1000,
      6 * 60 * 60 * 1000,
      12 * 60 * 60 * 1000,
      24 * 60 * 60 * 1000,
      48 * 60 * 60 * 1000,
    ];
    for (const step of candidates) {
      if (step >= rawStepMs) {
        return step;
      }
    }
    return candidates[candidates.length - 1];
  }

  function computeTimelineTrackWidthPx() {
    const railW = getTimelineRailWidthPx();
    const scrollerWidth =
      els.timelineScroller &&
        typeof els.timelineScroller.clientWidth === "number" &&
        els.timelineScroller.clientWidth > 0
        ? els.timelineScroller.clientWidth
        : 1200;
    const baseTrackWidth = Math.max(240, scrollerWidth - railW);
    return Math.max(baseTrackWidth, Math.round(baseTrackWidth * state.timeline.zoom));
  }

  function getTimelineMaxScrollLeft() {
    if (!els.timelineScroller) {
      return 0;
    }
    const clientW = els.timelineScroller.clientWidth || 0;
    const computedW = getTimelineRailWidthPx() + computeTimelineTrackWidthPx();
    const scrollW = Math.max(els.timelineScroller.scrollWidth || 0, computedW);
    return Math.max(0, scrollW - clientW);
  }

  function updateTimelineNowButtonState() {
    if (!els.timelineSnapNow || !els.timelineScroller) {
      return;
    }
    const maxScroll = getTimelineMaxScrollLeft();
    const inHistory = maxScroll > 4 && !state.timeline.pinnedToLive;
    els.timelineSnapNow.classList.toggle("is-history-mode", inHistory);
  }

  function syncTimelineRangeButtons() {
    if (!Array.isArray(els.timelineRangeButtons)) {
      return;
    }
    const isZoomed = Math.abs((state.timeline.zoom || 1) - 1) > 0.001;
    els.timelineRangeButtons.forEach((btn) => {
      if (!btn || !btn.dataset) {
        return;
      }
      const btnHours = Number(btn.dataset.timelineHours);
      const isActive = !isZoomed && btnHours === state.timeline.rangeHours;
      btn.classList.toggle("is-active", isActive);
      btn.setAttribute("aria-pressed", isActive ? "true" : "false");
    });
  }

  function renderTimelineSummaryStrip(summary) {
    if (!summary) {
      return;
    }
    if (els.timelineMetricUtil) {
      const activeText = formatTimelineDuration(summary.active_seconds);
      const idleText = formatTimelineDuration(summary.idle_seconds);
      els.timelineMetricUtil.textContent = `Active ${activeText} · Idle ${idleText}`;
      const utilPct =
        typeof summary.utilization_pct === "number" ? summary.utilization_pct.toFixed(1) : "0.0";
      const gaps = typeof summary.idle_gaps_count === "number" ? summary.idle_gaps_count : 0;
      const utilTip = `Utilization ${utilPct}% · ${gaps} idle gap${gaps === 1 ? "" : "s"}`;
      els.timelineMetricUtil.setAttribute("data-tooltip-compact", "true");
      setCustomTooltip(els.timelineMetricUtil, utilTip, utilTip);
    }

    if (els.timelineMetricCompute) {
      const cloudSec = typeof summary.cloud_seconds === "number" ? summary.cloud_seconds : 0;
      const localSec = typeof summary.local_seconds === "number" ? summary.local_seconds : 0;
      if (cloudSec + localSec > 0) {
        const cloudPct = Math.max(0, Math.min(100, Math.round(summary.cloud_pct || 0)));
        const localPct = Math.max(0, 100 - cloudPct);
        els.timelineMetricCompute.textContent = `Cloud ${cloudPct}% · Local ${localPct}%`;
        const inTok = formatTimelineTokens(summary.total_input_tokens);
        const outTok = formatTimelineTokens(summary.total_output_tokens);
        const computeTip =
          `Cloud AI ${formatTimelineDuration(cloudSec)} · Local ${formatTimelineDuration(localSec)}\n` +
          `Tokens: ${inTok} in · ${outTok} out`;
        els.timelineMetricCompute.setAttribute("data-tooltip-compact", "true");
        setCustomTooltip(els.timelineMetricCompute, computeTip, computeTip);
      } else {
        els.timelineMetricCompute.textContent = "Cloud — · Local —";
        els.timelineMetricCompute.setAttribute("data-tooltip-compact", "true");
        setCustomTooltip(els.timelineMetricCompute, "No transcript activity in this window");
      }
    }

    if (els.timelineMetricNet) {
      const rxText = formatTimelineBytes(summary.net_rx_bytes);
      const txText = formatTimelineBytes(summary.net_tx_bytes);
      els.timelineMetricNet.textContent = `Net ↓ ${rxText} · ↑ ${txText}`;
      const netTip = `Non-loopback network transfer in window\nRX ${rxText} · TX ${txText}`;
      els.timelineMetricNet.setAttribute("data-tooltip-compact", "true");
      setCustomTooltip(els.timelineMetricNet, netTip, netTip);
    }
  }

