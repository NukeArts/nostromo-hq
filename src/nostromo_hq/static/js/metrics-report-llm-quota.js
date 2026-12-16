  /* Remaining quota overlays for the shared LLM activity chart. */

  const LLM_QUOTA_MODES = {
    "quota-5h": { field: "5h", label: "5h" },
    "quota-weekly": { field: "weekly", label: "Wk" },
  };

  function _llmQuotaMode(mode) {
    return Object.hasOwn(LLM_QUOTA_MODES, mode) ? LLM_QUOTA_MODES[mode] : null;
  }

  function _llmQuotaValue(bucket, provider, quota) {
    const value = bucket?.[`${provider}_${quota.field}`];
    return Number.isFinite(value) && value >= 0 && value <= 100 ? value : null;
  }

  function formatLlmQuotaChips(bucket, mode) {
    const quota = _llmQuotaMode(mode);
    if (!quota) return [];
    return LLM_PROVIDER_SERIES.filter((provider) => !provider.optional).flatMap((provider) => {
      const value = _llmQuotaValue(bucket, provider.key, quota);
      const label = provider.key === "openai" ? "Codex" : provider.label;
      return value === null ? [] : [`${label} ${quota.label}: ${value}%`];
    });
  }

  function _llmQuotaSvgEl(parent, tag, className, attrs) {
    const node = document.createElementNS(SVG_NS, tag);
    node.setAttribute("class", className);
    for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, String(value));
    parent.appendChild(node);
    return node;
  }

  const LLM_QUOTA_MAX_BRIDGE_SEC = 900;

  function _llmQuotaBucketStepSec(timestamps) {
    if (!Array.isArray(timestamps) || timestamps.length < 2) return 0;
    let minPos = Infinity;
    for (let i = 1; i < timestamps.length; i += 1) {
      const a = timestamps[i - 1];
      const b = timestamps[i];
      if (Number.isFinite(a) && Number.isFinite(b) && b > a && b - a < minPos) minPos = b - a;
    }
    return Number.isFinite(minPos) ? minPos : 0;
  }

  function _hasGapInRange(hasGapBefore, fromIdx, toIdx) {
    for (let k = fromIdx; k <= toIdx; k += 1) {
      if (hasGapBefore(k)) return true;
    }
    return false;
  }

  function buildLlmQuotaOverlay(svg, buckets, quota, xFor, yFor, hasGapBefore, timestamps) {
    const canBridge = Array.isArray(timestamps) && timestamps.length === buckets.length;
    const maxBridgeSec = canBridge
      ? Math.max(LLM_QUOTA_MAX_BRIDGE_SEC, _llmQuotaBucketStepSec(timestamps) * 3)
      : 0;

    const series = LLM_PROVIDER_SERIES.filter((provider) => !provider.optional).map((provider) => {
      const values = buckets.map((bucket) => _llmQuotaValue(bucket, provider.key, quota));
      const hoverValues = values.slice();
      const segments = [];
      let segment = [];
      let prevIdx = -1;

      values.forEach((value, idx) => {
        if (value === null) {
          if (!canBridge && segment.length) {
            segments.push(segment);
            segment = [];
            prevIdx = -1;
          }
          return;
        }
        const breakBefore = canBridge
          ? prevIdx >= 0 &&
            (_hasGapInRange(hasGapBefore, prevIdx + 1, idx) ||
              !Number.isFinite(timestamps[prevIdx]) ||
              !Number.isFinite(timestamps[idx]) ||
              timestamps[idx] - timestamps[prevIdx] > maxBridgeSec)
          : hasGapBefore(idx);

        if (breakBefore && segment.length) {
          segments.push(segment);
          segment = [];
        } else if (canBridge && prevIdx >= 0 && idx > prevIdx + 1) {
          const v0 = values[prevIdx];
          for (let k = prevIdx + 1; k < idx; k += 1) {
            const frac = (k - prevIdx) / (idx - prevIdx);
            hoverValues[k] = v0 + (value - v0) * frac;
          }
        }
        segment.push([xFor(idx).toFixed(1), yFor(value).toFixed(1)]);
        prevIdx = idx;
      });
      if (segment.length) segments.push(segment);

      const lines = [];
      for (const points of segments) {
        if (points.length === 1) {
          const [[cx, cy]] = points;
          _llmQuotaSvgEl(svg, "circle", `metrics-llm-quota-point ${provider.cls}`, { cx, cy, r: 2.5 });
        } else {
          lines.push(`M${points.map(([x, y]) => `${x},${y}`).join(" L")}`);
        }
      }
      if (lines.length) {
        _llmQuotaSvgEl(svg, "path", `metrics-llm-overlay-line is-quota ${provider.cls}`, {
          d: lines.join(" "),
        });
      }
      return { values: hoverValues, cls: provider.cls, hasData: segments.length > 0 };
    });

    return {
      hasData: series.some((provider) => provider.hasData),
      addHoverDots() {
        const dots = series.map(({ cls }) =>
          _llmQuotaSvgEl(svg, "circle", `metrics-llm-hover-dot is-quota ${cls} hidden`, { r: 3.5 })
        );
        return (idx) => {
          series.forEach(({ values }, i) => {
            const value = values[idx];
            const dot = dots[i];
            dot.classList.toggle("hidden", value == null);
            if (value == null) return;
            dot.setAttribute("cx", xFor(idx).toFixed(1));
            dot.setAttribute("cy", yFor(value).toFixed(1));
          });
        };
      },
    };
  }
