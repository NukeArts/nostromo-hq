  function ensureWorkflowCycleBucket(cycleMap, cycleNum) {
    if (!cycleMap.has(cycleNum)) {
      cycleMap.set(cycleNum, {
        cycle: cycleNum,
        devEntryMeta: null,
        qaEntryMeta: null,
        uiEntryMeta: null,
        devStage: null,
        qaStage: null,
        uiStage: null,
      });
    }
    return cycleMap.get(cycleNum);
  }

  function isNonSkippedWorkflowStage(stageObj) {
    return Boolean(stageObj && String(stageObj.status || "").trim().toLowerCase() !== "skipped");
  }

  function bucketWorkflowContextEntries(scopedEntries) {
    let specEntryMeta = null;
    let designEntryMeta = null;
    let latestGitEventMeta = null;
    let latestTerminalStatusMeta = null;
    const cycleMap = new Map();
    let inferredCycle = 0;

    const resolveCycle = (content, field, advanceOnVerify) => {
      const explicit = parseWorkflowCycleHint(content);
      if (explicit !== null) return explicit;
      let target = inferredCycle > 0 ? inferredCycle : 1;
      while (cycleMap.has(target) && cycleMap.get(target)[field]) {
        target += 1;
      }
      if (advanceOnVerify && cycleMap.has(target)) {
        const existing = cycleMap.get(target);
        if (existing.qaEntryMeta || existing.uiEntryMeta) target += 1;
      }
      return target;
    };

    for (const item of scopedEntries) {
      const entry = item.entry;
      const kind = String(entry.kind || "").trim().toLowerCase();
      const content = typeof entry.content === "string" ? entry.content : "";

      if (kind === "spec") {
        specEntryMeta = item;
      } else if (isDesignArtifactEntry(entry)) {
        designEntryMeta = item;
      } else if (kind === "handoff") {
        const target = resolveCycle(content, "devEntryMeta", true);
        inferredCycle = Math.max(inferredCycle, target);
        ensureWorkflowCycleBucket(cycleMap, target).devEntryMeta = item;
      } else if (kind === "qa_report") {
        const target = resolveCycle(content, "qaEntryMeta", false);
        inferredCycle = Math.max(inferredCycle, target);
        ensureWorkflowCycleBucket(cycleMap, target).qaEntryMeta = item;
      } else if (kind === "ui_grade") {
        const target = resolveCycle(content, "uiEntryMeta", false);
        inferredCycle = Math.max(inferredCycle, target);
        ensureWorkflowCycleBucket(cycleMap, target).uiEntryMeta = item;
      } else if (kind === "git_event") {
        latestGitEventMeta = item;
      } else if (kind === "status_change" && WORKFLOW_TERMINAL_STATUS_CHANGE_RE.test(content)) {
        latestTerminalStatusMeta = item;
      }
    }

    return {
      specEntryMeta,
      designEntryMeta,
      latestGitEventMeta,
      latestTerminalStatusMeta,
      cycleMap,
    };
  }

  function mergeLiveRunStageHistory(cycleMap, history) {
    let bossStage = null;
    let designStage = null;
    let shipStage = null;

    const validCycle = (step) =>
      Number.isInteger(step.cycle) && step.cycle >= 1 && step.cycle <= WORKFLOW_MAX_EXPLICIT_CYCLE
        ? step.cycle
        : 1;

    for (const step of history) {
      const stepKey = String(step.step || "").trim().toLowerCase();
      const roleKey = String(step.role || "").trim().toLowerCase();
      const stageUpper = String(step.stage || "").trim().toUpperCase();
      if (stepKey === "boss" || stageUpper === "BOSS-PLAN") {
        bossStage = step;
      } else if (stepKey === "design" || roleKey === "ui-designer" || stageUpper === "UI-DESIGNER") {
        designStage = step;
      } else if (stepKey === "ship" || stageUpper === "BOSS-SHIP") {
        shipStage = step;
      } else if (stepKey === "dev" || roleKey === "dev") {
        ensureWorkflowCycleBucket(cycleMap, validCycle(step)).devStage = step;
      } else if (stepKey === "verify" || roleKey === "qa" || roleKey === "ui-grader") {
        const bucket = ensureWorkflowCycleBucket(cycleMap, validCycle(step));
        if (roleKey === "ui-grader" || stageUpper.startsWith("UI-GRADER")) {
          bucket.uiStage = step;
        } else {
          bucket.qaStage = step;
        }
      }
    }

    return { bossStage, designStage, shipStage };
  }

  function makeWorkflowGraphNode(opts) {
    const node = {
      id: opts.id,
      kind: opts.kind,
      label: opts.label,
      fullLabel: opts.fullLabel,
      state: opts.state,
      statusText: opts.statusText,
      cycle: opts.cycle ?? null,
      verdict: opts.verdict ?? null,
      entryMeta: opts.entryMeta ?? null,
      timestamp: opts.timestamp ?? null,
      detailNote: opts.detailNote || "",
      tooltip: "",
      ariaLabel: "",
    };
    node.tooltip = formatWorkflowNodeTooltip(node);
    const clickSuffix = node.entryMeta ? " — click to inspect in Full Timeline" : "";
    node.ariaLabel = `${node.fullLabel}: ${node.statusText}${clickSuffix}`;
    return node;
  }

  function buildWorkflowInitialNodes(ctx) {
    const {
      isLive, isShipActive, currentStageUpper, activeRoles, hasAnyCycleProgress,
      hasDesign, isDone, specEntryMeta, designEntryMeta, bossStage, designStage,
    } = ctx;

    const specActive = Boolean(
      isLive &&
      !isShipActive &&
      (currentStageUpper === "BOSS-PLAN" ||
        (bossStage && bossStage.status === "running") ||
        (activeRoles.includes("boss") && !hasAnyCycleProgress))
    );
    let specState = "pending";
    let specStatusText = "Pending";
    let specNote = "";
    if (specActive) {
      specState = "active";
      specStatusText = "Live";
      specNote = "Planning ticket specification";
    } else if (bossStage && bossStage.status === "failed") {
      specState = "failed";
      specStatusText = "Fail";
      specNote =
        bossStage.exit_code !== null && bossStage.exit_code !== undefined
          ? `Exit ${bossStage.exit_code}`
          : "Boss plan failed";
    } else if (
      specEntryMeta ||
      (bossStage && (bossStage.status === "passed" || bossStage.status === "completed")) ||
      hasDesign ||
      hasAnyCycleProgress ||
      isDone ||
      isShipActive
    ) {
      specState = "passed";
      specStatusText = "Done";
    }

    const initialNodes = [
      makeWorkflowGraphNode({
        id: "spec",
        kind: "spec",
        label: "Spec",
        fullLabel: "Boss Spec",
        state: specState,
        statusText: specStatusText,
        entryMeta: specEntryMeta,
        timestamp:
          (specEntryMeta && specEntryMeta.entry.created_at) ||
          (bossStage && (bossStage.finished_at || bossStage.started_at)) ||
          null,
        detailNote: specNote,
      }),
    ];

    if (!hasDesign) return initialNodes;

    const designActive = Boolean(
      isLive &&
      (currentStageUpper === "UI-DESIGNER" ||
        activeRoles.includes("ui-designer") ||
        (designStage && designStage.status === "running"))
    );
    let designState = "pending";
    let designStatusText = "Pending";
    let designNote = "";
    if (designActive) {
      designState = "active";
      designStatusText = "Live";
      designNote = "Authoring DESIGN.md";
    } else if (designStage && designStage.status === "failed") {
      designState = "failed";
      designStatusText = "Fail";
      designNote =
        designStage.exit_code !== null && designStage.exit_code !== undefined
          ? `Exit ${designStage.exit_code}`
          : "UI Designer failed";
    } else if (designStage && designStage.status === "skipped" && !designEntryMeta) {
      designState = "skipped";
      designStatusText = "Skip";
      designNote = "UI Design skipped";
    } else if (
      designEntryMeta ||
      (designStage && (designStage.status === "passed" || designStage.status === "completed")) ||
      hasAnyCycleProgress ||
      isDone ||
      isShipActive
    ) {
      designState = "passed";
      designStatusText = "Done";
    }
    initialNodes.push(
      makeWorkflowGraphNode({
        id: "design",
        kind: "design",
        label: "Design",
        fullLabel: "UI Design",
        state: designState,
        statusText: designStatusText,
        entryMeta: designEntryMeta,
        timestamp:
          (designEntryMeta && designEntryMeta.entry.created_at) ||
          (designStage && (designStage.finished_at || designStage.started_at)) ||
          null,
        detailNote: designNote,
      })
    );
    return initialNodes;
  }

  function buildWorkflowVerifierNode(
    gateKind, shortLabel, fullRoleLabel, entryMeta, stageObj, roleName, cNum, hasLaterCycle, ctx
  ) {
    const { isLive, liveCycleNum, activeRoles, isDone, isShipActive } = ctx;
    const content = entryMeta && typeof entryMeta.entry.content === "string" ? entryMeta.entry.content : "";
    const parsedVerdict = parseReportVerdict(content);
    const stageVerdict =
      stageObj && (stageObj.verdict === "pass" || stageObj.verdict === "fail") ? stageObj.verdict : null;
    const resolvedVerdict = parsedVerdict || stageVerdict;
    const gateActive = Boolean(
      isLive &&
      ((stageObj && stageObj.status === "running") ||
        (liveCycleNum === cNum && activeRoles.includes(roleName)))
    );

    let vState = "pending";
    let vStatusText = "Pending";
    let vNote = "";
    if (gateActive) {
      vState = "active";
      vStatusText = "Live";
      vNote = `Verifying Cycle ${cNum}`;
    } else if (resolvedVerdict === "fail" || (stageObj && stageObj.status === "failed")) {
      vState = "failed";
      vStatusText = "Fail";
      if (stageObj && stageObj.exit_code !== null && stageObj.exit_code !== undefined && stageObj.exit_code !== 0) {
        vNote = `Exit ${stageObj.exit_code}`;
      }
    } else if (resolvedVerdict === "pass" || (stageObj && stageObj.status === "passed")) {
      vState = "passed";
      vStatusText = "Pass";
    } else if (stageObj && stageObj.status === "skipped" && !entryMeta) {
      vState = "skipped";
      vStatusText = "Skip";
    } else if (entryMeta) {
      vState = isDone || isShipActive ? "passed" : "pending";
      vStatusText = isDone || isShipActive ? "Done" : "Logged";
      vNote = isDone || isShipActive ? "" : "Verdict not parsed";
    } else if (stageObj && stageObj.status === "completed") {
      vState = isDone || isShipActive ? "passed" : hasLaterCycle ? "failed" : "passed";
      vStatusText = isDone || isShipActive ? "Pass" : hasLaterCycle ? "Fail" : "Done";
    }

    return makeWorkflowGraphNode({
      id: `${gateKind}-c${cNum}`,
      kind: gateKind,
      label: shortLabel,
      fullLabel: `${fullRoleLabel} · Cycle ${cNum}`,
      state: vState,
      statusText: vStatusText,
      cycle: cNum,
      verdict: resolvedVerdict,
      entryMeta,
      timestamp:
        (entryMeta && entryMeta.entry.created_at) ||
        (stageObj && (stageObj.finished_at || stageObj.started_at)) ||
        null,
      detailNote: vNote,
    });
  }

  function buildWorkflowCycleGroup(cNum, hasLaterCycle, bucket, ctx) {
    const { isLive, liveCycleNum, activeRoles, isDone, isShipActive, effectiveRun, hasAnyUiEvidence, skipUi } =
      ctx;
    const hasMeaningfulCycleUiStage = isNonSkippedWorkflowStage(bucket.uiStage);
    const hasVerifyActivity = Boolean(
      bucket.qaEntryMeta ||
      bucket.uiEntryMeta ||
      bucket.qaStage ||
      hasMeaningfulCycleUiStage ||
      (isLive &&
        liveCycleNum === cNum &&
        (activeRoles.includes("qa") || activeRoles.includes("ui-grader")))
    );

    const devActive = Boolean(
      isLive &&
      ((bucket.devStage && bucket.devStage.status === "running") ||
        (liveCycleNum === cNum && activeRoles.includes("dev")))
    );
    let devState = "pending";
    let devStatusText = "Pending";
    let devNote = "";
    if (devActive) {
      devState = "active";
      devStatusText = "Live";
      devNote = `Implementing Cycle ${cNum}`;
    } else if (bucket.devStage && bucket.devStage.status === "failed") {
      devState = "failed";
      devStatusText = "Fail";
      devNote =
        bucket.devStage.exit_code !== null && bucket.devStage.exit_code !== undefined
          ? `Exit ${bucket.devStage.exit_code}`
          : `Dev Cycle ${cNum} failed`;
    } else if (
      bucket.devEntryMeta ||
      (bucket.devStage && (bucket.devStage.status === "passed" || bucket.devStage.status === "completed")) ||
      hasVerifyActivity ||
      hasLaterCycle ||
      isDone ||
      isShipActive
    ) {
      devState = "passed";
      devStatusText = "Done";
    }

    const devNode = makeWorkflowGraphNode({
      id: `dev-c${cNum}`,
      kind: "dev",
      label: "Dev",
      fullLabel: `Dev · Cycle ${cNum}`,
      state: devState,
      statusText: devStatusText,
      cycle: cNum,
      entryMeta: bucket.devEntryMeta,
      timestamp:
        (bucket.devEntryMeta && bucket.devEntryMeta.entry.created_at) ||
        (bucket.devStage && (bucket.devStage.finished_at || bucket.devStage.started_at)) ||
        null,
      detailNote: devNote,
    });

    const qaNode = buildWorkflowVerifierNode(
      "qa", "QA", "QA", bucket.qaEntryMeta, bucket.qaStage, "qa", cNum, hasLaterCycle, ctx
    );
    const verifiers = [qaNode];
    const omitPastContextOnlyUi = Boolean(
      !effectiveRun && !hasAnyUiEvidence && hasLaterCycle && !bucket.uiEntryMeta && !hasMeaningfulCycleUiStage
    );
    const includeUiInCycle = Boolean(
      (!skipUi && !omitPastContextOnlyUi) ||
      bucket.uiEntryMeta ||
      hasMeaningfulCycleUiStage ||
      (isLive && liveCycleNum === cNum && activeRoles.includes("ui-grader"))
    );
    if (includeUiInCycle) {
      verifiers.push(
        buildWorkflowVerifierNode(
          "ui", "UI", "UI Grader", bucket.uiEntryMeta, bucket.uiStage, "ui-grader", cNum, hasLaterCycle, ctx
        )
      );
    }

    return {
      cycle: cNum,
      dev: devNode,
      verifiers,
      failed: devNode.state === "failed" || verifiers.some((vNode) => vNode.state === "failed"),
      active: devNode.state === "active" || verifiers.some((vNode) => vNode.state === "active"),
    };
  }

  function buildWorkflowTerminalNode(ctx) {
    const {
      detail, effectiveRun, shipStage, latestGitEventMeta, latestTerminalStatusMeta,
      isShipActive, isDone, isBlocked, isRunFailed, isMergeConflict,
    } = ctx;

    const terminalEntryMeta = isDone
      ? latestGitEventMeta || latestTerminalStatusMeta || null
      : isBlocked || isRunFailed
        ? latestTerminalStatusMeta || latestGitEventMeta || null
        : null;
    const shipExitCode =
      shipStage && shipStage.exit_code !== null && shipStage.exit_code !== undefined
        ? shipStage.exit_code
        : effectiveRun && effectiveRun.exit_code !== null && effectiveRun.exit_code !== undefined
          ? effectiveRun.exit_code
          : null;
    let termLabel = "Ship";
    let termFullLabel = "Boss Ship";
    let termState = "pending";
    let termStatusText = "Pending";
    let termNote = "";

    if (isShipActive) {
      termState = "active";
      termStatusText = "Live";
      termNote = "Merging and shipping ticket";
    } else if (isDone) {
      termFullLabel = "Ship / Done";
      termState = "passed";
      termStatusText = "Done";
    } else if (isBlocked) {
      termLabel = "Blocked";
      termFullLabel = isMergeConflict ? "Blocked · Merge Conflict" : "Blocked";
      termState = "failed";
      termStatusText = isMergeConflict ? "Conflict" : "Halted";
      if (effectiveRun && effectiveRun.failure_reason) {
        termNote = sanitizeWorkflowTooltipSegment(effectiveRun.failure_reason, 56);
      }
    } else if (isRunFailed) {
      termLabel = "Aborted";
      termFullLabel = "Run Aborted";
      termState = "failed";
      termStatusText = shipExitCode !== null ? `Exit ${shipExitCode}` : "Fail";
      if (effectiveRun && (effectiveRun.failure_reason || effectiveRun.friction_summary)) {
        termNote = sanitizeWorkflowTooltipSegment(
          effectiveRun.failure_reason || effectiveRun.friction_summary,
          56
        );
      }
    }

    return makeWorkflowGraphNode({
      id: "ship",
      kind: "ship",
      label: termLabel,
      fullLabel: termFullLabel,
      state: termState,
      statusText: termStatusText,
      entryMeta: terminalEntryMeta,
      timestamp:
        (terminalEntryMeta && terminalEntryMeta.entry.created_at) ||
        (shipStage && (shipStage.finished_at || shipStage.started_at)) ||
        (effectiveRun && effectiveRun.finished_at) ||
        (detail && detail.updated_at && (isDone || isBlocked) ? detail.updated_at : null),
      detailNote: termNote,
    });
  }

  function computeWorkflowNodeStatuses(ctx) {
    const initialNodes = buildWorkflowInitialNodes(ctx);
    const cycles = ctx.cycleNumbers.map((cNum, idx) =>
      buildWorkflowCycleGroup(
        cNum,
        idx < ctx.cycleNumbers.length - 1,
        ctx.cycleMap.get(cNum),
        ctx
      )
    );
    const terminalNode = buildWorkflowTerminalNode(ctx);
    return { initialNodes, cycles, terminalNode };
  }

  function computeWorkflowBounceEdges(cycles) {
    const bounces = [];
    for (let idx = 0; idx < cycles.length - 1; idx += 1) {
      const curr = cycles[idx];
      const next = cycles[idx + 1];
      const failedVerifiers = curr.verifiers.filter((vNode) => vNode.state === "failed");
      const reasons = failedVerifiers.map((vNode) => vNode.label);
      const fromNode = failedVerifiers[0] || curr.verifiers[0] || curr.dev;
      const shortLabel =
        reasons.length >= 2
          ? "QA+UI ✕"
          : reasons.length === 1
            ? `${reasons[0]} ✕`
            : "Fix";
      const reasonText = reasons.length > 0 ? reasons.join(" + ") : "Fix loop";
      bounces.push({
        id: `bounce-c${curr.cycle}-c${next.cycle}`,
        fromCycle: curr.cycle,
        toCycle: next.cycle,
        fromNodeId: fromNode.id,
        toNodeId: next.dev.id,
        reasons: reasons.length > 0 ? reasons : ["Fix"],
        shortLabel,
        label: `Bounce C${curr.cycle} → C${next.cycle} (${reasonText})`,
      });
    }
    return bounces;
  }

  function _attachWorkflowGraphRuntimes(allNodes, effectiveRun) {
    if (!effectiveRun || typeof resolveWorkflowNodeRuntime !== "function") return;
    for (const node of allNodes) {
      const runtime = resolveWorkflowNodeRuntime(effectiveRun, node.kind, node.cycle, node.state);
      if (!runtime) continue;
      node.runtime = runtime;
      node.llmInfo =
        typeof formatCompactLlmInfo === "function"
          ? formatCompactLlmInfo(runtime.model, runtime.effort, runtime.engine)
          : null;
      node.tooltip = formatWorkflowNodeTooltip(node);
    }
  }

  function _buildWorkflowGraphSummary(allNodes, cycles, bounces, terminalNode, effectiveRun, isLive, liveCycleNum) {
    const cycleCount = cycles.length;
    const bounceCount = bounces.length;
    const maxCycles =
      effectiveRun && Number.isInteger(effectiveRun.max_cycles) && effectiveRun.max_cycles >= 1
        ? effectiveRun.max_cycles
        : 3;
    const cycleSummaryPart =
      isLive && liveCycleNum !== null
        ? `Cycle ${liveCycleNum}/${maxCycles}`
        : cycleCount === 1
          ? "1 cycle"
          : `${cycleCount} cycles`;
    const bounceSummaryPart =
      bounceCount > 0
        ? bounceCount === 1
          ? "1 bounce"
          : `${bounceCount} bounces`
        : isLive
          ? "Live"
          : terminalNode.state === "passed"
            ? "Clean pass"
            : terminalNode.state === "failed"
              ? terminalNode.label
              : "In progress";
    return {
      cycleCount,
      bounceCount,
      text: `${cycleSummaryPart} · ${bounceSummaryPart}`,
      hasClickableNodes: allNodes.some((node) => Boolean(node.entryMeta)),
    };
  }

  function deriveBossWorkflowGraph(detail, ticketRun = null) {
    if (!detail && !ticketRun) return null;
    const reopenBoundary = findWorkflowReopenBoundary(detail);
    const effectiveRun = isStalePreReopenRun(detail, ticketRun, reopenBoundary) ? null : ticketRun;
    if ((detail && isResearchProject(detail.project)) || (effectiveRun && isResearchRun(effectiveRun))) {
      return null;
    }

    const detailStatus = String((detail && detail.status) || "").trim().toLowerCase();
    const scopedEntries = getScopedWorkflowContextEntries(detail, reopenBoundary);
    const history =
      effectiveRun && Array.isArray(effectiveRun.stage_history)
        ? effectiveRun.stage_history.filter((item) => item && typeof item === "object")
        : [];
    const isLive = Boolean(effectiveRun && effectiveRun.status === "running");
    const inferredLive = effectiveRun
      ? inferRolesAndCycleFromStage(effectiveRun)
      : { roles: [], stage: "", cycle: null };
    const activeRoles = isLive ? inferredLive.roles : [];
    const currentStageUpper = inferredLive.stage || "";

    const bucketed = bucketWorkflowContextEntries(scopedEntries);
    const { specEntryMeta, designEntryMeta, latestGitEventMeta, latestTerminalStatusMeta, cycleMap } =
      bucketed;
    const hasWorkflowContextActivity = Boolean(
      specEntryMeta || designEntryMeta || cycleMap.size > 0 || latestGitEventMeta
    );
    if (!hasWorkflowContextActivity && !effectiveRun) return null;

    const { bossStage, designStage, shipStage } = mergeLiveRunStageHistory(cycleMap, history);
    const liveCycleNum =
      isLive &&
      Number.isInteger(inferredLive.cycle) &&
      inferredLive.cycle >= 1 &&
      inferredLive.cycle <= WORKFLOW_MAX_EXPLICIT_CYCLE
        ? inferredLive.cycle
        : null;
    if (
      liveCycleNum !== null &&
      (activeRoles.includes("dev") || activeRoles.includes("qa") || activeRoles.includes("ui-grader"))
    ) {
      ensureWorkflowCycleBucket(cycleMap, liveCycleNum);
    }
    if (cycleMap.size === 0) ensureWorkflowCycleBucket(cycleMap, 1);

    const cycleNumbers = Array.from(cycleMap.keys()).sort((a, b) => a - b);
    const hasDesign = Boolean(
      designEntryMeta ||
      isNonSkippedWorkflowStage(designStage) ||
      (isLive && (activeRoles.includes("ui-designer") || currentStageUpper === "UI-DESIGNER"))
    );
    const hasAnyUiEvidence =
      (isLive && activeRoles.includes("ui-grader")) ||
      cycleNumbers.some((cNum) => {
        const b = cycleMap.get(cNum);
        return Boolean(b.uiEntryMeta || isNonSkippedWorkflowStage(b.uiStage));
      });
    const skipUi = hasAnyUiEvidence
      ? false
      : Boolean(
          (effectiveRun && effectiveRun.skip_ui === true) ||
          (!effectiveRun && (detailStatus === "done" || detailStatus === "blocked"))
        );
    const hasAnyCycleProgress = cycleNumbers.some((cNum) => {
      const b = cycleMap.get(cNum);
      return Boolean(
        b.devEntryMeta || b.qaEntryMeta || b.uiEntryMeta || b.devStage || b.qaStage ||
        isNonSkippedWorkflowStage(b.uiStage)
      );
    });
    const isShipActive = Boolean(
      isLive &&
      (currentStageUpper === "BOSS-SHIP" ||
        (shipStage && shipStage.status === "running") ||
        (activeRoles.includes("boss") && hasAnyCycleProgress && currentStageUpper !== "BOSS-PLAN"))
    );
    const isBlocked = detailStatus === "blocked";
    const isDone = Boolean(
      !isBlocked &&
      detailStatus !== "open" &&
      (detailStatus === "done" ||
        (effectiveRun && effectiveRun.status === "succeeded") ||
        (shipStage && (shipStage.status === "passed" || shipStage.status === "completed")))
    );
    const isRunFailed = Boolean(
      (effectiveRun && effectiveRun.status === "failed") || (shipStage && shipStage.status === "failed")
    );
    const isMergeConflict = Boolean(
      currentStageUpper === "MERGE-CONFLICT" ||
      (effectiveRun &&
        typeof effectiveRun.failure_reason === "string" &&
        /\bmerge\s+conflict\b/i.test(effectiveRun.failure_reason))
    );

    const { initialNodes, cycles, terminalNode } = computeWorkflowNodeStatuses({
      detail, effectiveRun, cycleMap, cycleNumbers, isLive, liveCycleNum, activeRoles,
      currentStageUpper, hasDesign, hasAnyUiEvidence, skipUi, hasAnyCycleProgress,
      isShipActive, isBlocked, isDone, isRunFailed, isMergeConflict,
      specEntryMeta, designEntryMeta, latestGitEventMeta, latestTerminalStatusMeta,
      bossStage, designStage, shipStage,
    });
    const bounces = computeWorkflowBounceEdges(cycles);

    const allNodes = [
      ...initialNodes,
      ...cycles.flatMap((c) => [c.dev, ...c.verifiers]),
      terminalNode,
    ];
    _attachWorkflowGraphRuntimes(allNodes, effectiveRun);
    const summary = _buildWorkflowGraphSummary(
      allNodes, cycles, bounces, terminalNode, effectiveRun, isLive, liveCycleNum
    );

    return {
      ticketId:
        (detail && detail.id !== null && detail.id !== undefined ? detail.id : null) ??
        (effectiveRun && effectiveRun.ticket_id !== null && effectiveRun.ticket_id !== undefined
          ? effectiveRun.ticket_id
          : null),
      ticketKey: (detail && detail.ticket_key) || (effectiveRun && effectiveRun.ticket_key) || "",
      isLive,
      skipUi,
      hasDesign,
      initialNodes,
      cycles,
      bounces,
      terminal: terminalNode,
      summary,
    };
  }

  function buildWorkflowGraphFingerprint(graph) {
    if (!graph) {
      return "empty";
    }
    const parts = [
      `t:${graph.ticketId ?? ""}:${graph.ticketKey || ""}`,
      `s:${graph.summary.text}`,
      `d:${graph.hasDesign ? 1 : 0}:u:${graph.skipUi ? 1 : 0}`,
    ];
    const pushNode = (node) => {
      const entryId =
        node.entryMeta && node.entryMeta.entry
          ? `${node.entryMeta.entry.id ?? ""}@${node.entryMeta.contextIndex}`
          : "";
      const llmPart = node.llmInfo ? `${node.llmInfo.provider}:${node.llmInfo.label}` : "";
      parts.push(
        `n:${node.id}|${node.label}|${node.state}|${node.statusText}|${llmPart}|${entryId}|${node.tooltip}`
      );
    };
    for (const node of graph.initialNodes) {
      pushNode(node);
    }
    for (const cyc of graph.cycles) {
      parts.push(`c:${cyc.cycle}:${cyc.failed ? 1 : 0}:${cyc.active ? 1 : 0}`);
      pushNode(cyc.dev);
      for (const vNode of cyc.verifiers) {
        pushNode(vNode);
      }
    }
    pushNode(graph.terminal);
    for (const bounce of graph.bounces) {
      parts.push(
        `b:${bounce.id}|${bounce.fromNodeId}|${bounce.toNodeId}|${bounce.shortLabel}|${bounce.label}`
      );
    }
    return parts.join(";;");
  }

  function ensureBossWorkflowGraphEl() {
    if (els.bossWorkflowGraph) {
      return els.bossWorkflowGraph;
    }
    const existing = document.getElementById("boss-workflow-graph");
    if (existing) {
      els.bossWorkflowGraph = existing;
      return existing;
    }
    if (!els.bossCrewStepper) {
      return null;
    }
    const created = el("div", "workflow-graph hidden");
    created.id = "boss-workflow-graph";
    created.setAttribute("role", "group");
    created.setAttribute("aria-label", "Crew workflow and cycle bounce graph");
    els.bossCrewStepper.appendChild(created);
    els.bossWorkflowGraph = created;
    return created;
  }

  function createWorkflowForwardArrowSvg() {
    const svg = createWorkflowSvgEl("svg", {
      class: "wf-arrow-svg",
      width: "14",
      height: "14",
      viewBox: "0 0 14 14",
      "aria-hidden": "true",
      focusable: "false",
    });
    svg.appendChild(
      createWorkflowSvgEl("path", {
        class: "wf-edge-line",
        d: "M 0 7 L 10 7",
      })
    );
    svg.appendChild(
      createWorkflowSvgEl("polygon", {
        class: "wf-edge-head",
        points: "9,3.5 14,7 9,10.5",
      })
    );
    return svg;
  }

