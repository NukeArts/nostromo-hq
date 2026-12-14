  // Overview "active work first" helpers: honest standalone counts + compact idle line.
  const AUDIT_LOOP_RUN_PREFIXES = ["security-harden-loop:", "refactor-audit-loop:"];
  const QUALITY_CHAIN_RUN_PREFIX = "quality-chain:";

  function standaloneRunId(run) {
    return String((run && run.run_id) || "");
  }

  function isAuditLoopStandaloneRun(run) {
    const rid = standaloneRunId(run);
    return AUDIT_LOOP_RUN_PREFIXES.some((prefix) => rid.startsWith(prefix));
  }

  function standaloneRunProject(run) {
    const rid = standaloneRunId(run);
    const idx = rid.indexOf(":");
    if (idx >= 0 && idx < rid.length - 1) {
      return rid.slice(idx + 1);
    }
    return String((run && run.project) || "");
  }

  function getQualityChainProjects(runs) {
    const projects = new Set();
    for (const run of Array.isArray(runs) ? runs : []) {
      if (standaloneRunId(run).startsWith(QUALITY_CHAIN_RUN_PREFIX)) {
        projects.add(standaloneRunProject(run));
      }
    }
    return projects;
  }

  // Drops inner audit loops whose project already has a running quality chain.
  // Exact project match only (no prefix matching); loop-only runs are kept.
  function dedupeStandaloneRuns(runs) {
    const list = Array.isArray(runs) ? runs.filter(Boolean) : [];
    const chainProjects = getQualityChainProjects(list);
    return list.filter(
      (run) => !(isAuditLoopStandaloneRun(run) && chainProjects.has(standaloneRunProject(run)))
    );
  }

  function formatOverviewActiveBadge(liveCount, standaloneCount) {
    const standaloneText = `${standaloneCount} Standalone`;
    if (liveCount > 0 && standaloneCount > 0) {
      return `${liveCount} Running · ${standaloneText}`;
    }
    if (liveCount > 0) {
      return `${liveCount} Running`;
    }
    return standaloneCount > 0 ? standaloneText : "Idle";
  }

  function buildIdleSlotsSummary(openSlotLabels, liveCount) {
    const n = openSlotLabels.length;
    if (n === 0) {
      return null;
    }
    const text =
      liveCount === 0
        ? `${n} Crew ${n === 1 ? "Slot" : "Slots"} Idle — ready for tickets`
        : `${n} open ${n === 1 ? "slot" : "slots"} ready`;
    return { text, aria: `${text}: ${openSlotLabels.join(", ")}` };
  }

  function renderOverviewIdleLine(node, openSlotLabels, liveCount) {
    if (!node) {
      return;
    }
    const summary = buildIdleSlotsSummary(openSlotLabels, liveCount);
    if (!summary) {
      node.classList.add("hidden");
      clearNode(node);
      return;
    }
    const dot = el("span", "overview-idle-slots-dot");
    dot.setAttribute("aria-hidden", "true");
    replaceNodeChildren(node, dot, el("span", "overview-idle-slots-text", summary.text));
    node.classList.remove("hidden");
    node.setAttribute("aria-label", summary.aria);
    setCustomTooltip(node, openSlotLabels.join("\n"), summary.aria);
  }
