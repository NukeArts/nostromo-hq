  /* ========================================================================
     Overview Workspace Project Quality Posture (Security + Refactor Clean)
     Displays per-project Security & Refactor audit status + relative age.
     ======================================================================== */

  function formatRelativeAgeShort(isoTs) {
    if (!isoTs || typeof isoTs !== "string") {
      return "";
    }
    const ms = Date.parse(isoTs);
    if (!Number.isFinite(ms)) {
      return "";
    }
    const diffSec = Math.max(0, Math.floor((Date.now() - ms) / 1000));
    if (diffSec < 60) {
      return "just now";
    }
    const mins = Math.floor(diffSec / 60);
    if (mins < 60) {
      return `${mins}m ago`;
    }
    const hours = Math.floor(mins / 60);
    if (hours < 24) {
      return `${hours}h ago`;
    }
    const days = Math.floor(hours / 24);
    return `${days}d ago`;
  }

  function buildWorkspaceQualityChip(loopType, loop) {
    const label = loopType === "refactor" ? "⇄ Refactor" : "🛡 Security";
    const chip = el("span", "workspace-quality-chip mono");
    chip.setAttribute("data-quality-kind", loopType);

    if (!loop) {
      chip.classList.add("is-muted");
      chip.textContent = `${label}: —`;
      setCustomTooltip(chip, `${label} loop has not run yet for this project`);
      return chip;
    }

    const phase = String(loop.phase || "idle").toLowerCase();
    const round = Math.max(1, Number(loop.round) || 1);
    const maxRounds = Math.max(1, Number(loop.max_rounds) || 3);
    const sev = String(loop.target_severity || "medium").toUpperCase();
    const phaseInfo =
      typeof formatAuditLoopPhaseInfo === "function"
        ? formatAuditLoopPhaseInfo(loop)
        : { text: phase, variant: "neutral" };
    const ts = loop.finished_at || loop.updated_at || loop.started_at || null;
    const age = formatRelativeAgeShort(ts);

    if (loop.running) {
      chip.classList.add("is-running");
      chip.textContent = `${label}: ${phaseInfo.text}`;
      setCustomTooltip(
        chip,
        `${label} loop running (R${round}/${maxRounds} · ${sev}+ · ${phaseInfo.text})`
      );
      return chip;
    }

    if (phase === "clean") {
      chip.classList.add("is-clean");
      chip.textContent = age ? `${label}: Clean ✓ · ${age}` : `${label}: Clean ✓`;
      setCustomTooltip(
        chip,
        `${label} audited clean (${sev}+ · R${round}/${maxRounds}${
          ts ? ` · ${formatTimestamp(ts)}` : ""
        })`
      );
      return chip;
    }

    if (phase === "failed" || phase === "stalled" || phase === "max_rounds_reached") {
      chip.classList.add("is-warn");
      chip.textContent = `${label}: ${phaseInfo.text}`;
      setCustomTooltip(
        chip,
        `${label} loop ${phaseInfo.text.toLowerCase()} (R${round}/${maxRounds}${
          age ? ` · ${age}` : ""
        })`
      );
      return chip;
    }

    chip.classList.add("is-muted");
    chip.textContent = age ? `${label}: ${phaseInfo.text} · ${age}` : `${label}: ${phaseInfo.text}`;
    setCustomTooltip(chip, `${label} loop ${phaseInfo.text.toLowerCase()} (R${round}/${maxRounds})`);
    return chip;
  }

  function buildWorkspaceQualityRow(projectKey, payload = state.latestAuditLoops) {
    const loops = payload && Array.isArray(payload.loops) ? payload.loops : [];
    let secLoop = null;
    let refLoop = null;
    for (const item of loops) {
      if (!item || String(item.project || "") !== projectKey) {
        continue;
      }
      if (String(item.loop_type || "").toLowerCase() === "refactor") {
        refLoop = item;
      } else {
        secLoop = item;
      }
    }
    const row = el("div", "workspace-quality-row");
    row.setAttribute("data-project-quality", projectKey);
    row.appendChild(buildWorkspaceQualityChip("security", secLoop));
    row.appendChild(buildWorkspaceQualityChip("refactor", refLoop));
    return row;
  }

  function syncOverviewWorkspaceQualityRows(payload) {
    if (!els.workspacesBody || typeof els.workspacesBody.querySelectorAll !== "function") {
      return;
    }
    const rows = els.workspacesBody.querySelectorAll("[data-project-quality]");
    for (const row of rows) {
      const projectKey = row.getAttribute("data-project-quality");
      if (!projectKey) {
        continue;
      }
      const fresh = buildWorkspaceQualityRow(projectKey, payload);
      replaceNodeChildren(row, ...Array.from(fresh.children));
    }
  }
