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

  function buildLlmQuotaOverlay(svg, buckets, quota, xFor, yFor, hasGapBefore) {
    const series = LLM_PROVIDER_SERIES.filter((provider) => !provider.optional).map((provider) => {
      const values = buckets.map((bucket) => _llmQuotaValue(bucket, provider.key, quota));
      const segments = [];
      let segment = [];
      values.forEach((value, idx) => {
        if (value === null || hasGapBefore(idx)) {
          if (segment.length) segments.push(segment);
          segment = [];
        }
        if (value !== null) segment.push([xFor(idx).toFixed(1), yFor(value).toFixed(1)]);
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
      return { values, cls: provider.cls, hasData: segments.length > 0 };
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
