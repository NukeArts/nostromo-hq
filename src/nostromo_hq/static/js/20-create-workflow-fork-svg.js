  function createWorkflowForkSvg() {
    const svg = createWorkflowSvgEl("svg", {
      class: "wf-fork-svg",
      width: "18",
      height: "52",
      viewBox: "0 0 18 52",
      "aria-hidden": "true",
      focusable: "false",
    });
    svg.appendChild(
      createWorkflowSvgEl("path", {
        class: "wf-edge-line",
        d: "M 0 26 L 6 26 M 6 9 L 6 43 M 6 9 L 13 9 M 6 43 L 13 43",
      })
    );
    svg.appendChild(
      createWorkflowSvgEl("polygon", {
        class: "wf-edge-head",
        points: "12,6 17.5,9 12,12",
      })
    );
    svg.appendChild(
      createWorkflowSvgEl("polygon", {
        class: "wf-edge-head",
        points: "12,40 17.5,43 12,46",
      })
    );
    return svg;
  }

  function buildWorkflowBounceGeometry(x1, x2) {
    const startX = Number.isFinite(x1) ? x1 : 120;
    const endX = Number.isFinite(x2) ? x2 : 200;
    const span = endX - startX;
    const dir = span >= 0 ? 1 : -1;
    const r = Math.min(6, Math.abs(span) / 3);
    const yMid = 11;
    const d = `M ${startX.toFixed(1)} 0 L ${startX.toFixed(1)} ${(yMid - r).toFixed(1)} Q ${startX.toFixed(1)} ${yMid} ${(startX + dir * r).toFixed(1)} ${yMid} L ${(endX - dir * r).toFixed(1)} ${yMid} Q ${endX.toFixed(1)} ${yMid} ${endX.toFixed(1)} ${(yMid - r).toFixed(1)} L ${endX.toFixed(1)} 3.5`;
    const headPoints = `${(endX - 3.5).toFixed(1)},5.5 ${endX.toFixed(1)},0.5 ${(endX + 3.5).toFixed(1)},5.5`;
    const labelX = ((startX + endX) / 2).toFixed(1);
    return { d, headPoints, labelX };
  }

  function alignWorkflowBounceSvg(graphEl) {
    if (!graphEl || typeof graphEl.querySelector !== "function") {
      return false;
    }
    const canvas = graphEl.querySelector(".workflow-graph-canvas");
    const bounceSvg = graphEl.querySelector(".workflow-bounce-svg");
    if (!canvas || !bounceSvg || typeof canvas.getBoundingClientRect !== "function") {
      return false;
    }
    const canvasRect = canvas.getBoundingClientRect();
    if (!canvasRect || !Number.isFinite(canvasRect.width) || canvasRect.width <= 0) {
      if (typeof graphEl.setAttribute === "function") {
        graphEl.setAttribute("data-bounce-aligned", "0");
      }
      return false;
    }
    const totalW = Math.max(1, Math.round(canvasRect.width));
    bounceSvg.setAttribute("viewBox", `0 0 ${totalW} 24`);

    const groups =
      typeof bounceSvg.querySelectorAll === "function"
        ? Array.from(bounceSvg.querySelectorAll(".workflow-bounce-group"))
        : [];
    let allGroupsAligned = true;
    for (const grp of groups) {
      const fromId = grp.getAttribute("data-from-node");
      const toId = grp.getAttribute("data-to-node");
      if (!fromId || !toId) {
        continue;
      }
      const fromNode = canvas.querySelector(`[data-node-id="${fromId}"]`);
      const toNode = canvas.querySelector(`[data-node-id="${toId}"]`);
      if (
        !fromNode ||
        !toNode ||
        typeof fromNode.getBoundingClientRect !== "function" ||
        typeof toNode.getBoundingClientRect !== "function"
      ) {
        allGroupsAligned = false;
        continue;
      }
      const fromRect = fromNode.getBoundingClientRect();
      const toRect = toNode.getBoundingClientRect();
      if (!fromRect || !toRect || fromRect.width <= 0 || toRect.width <= 0) {
        allGroupsAligned = false;
        continue;
      }
      const x1 = fromRect.left - canvasRect.left + fromRect.width / 2;
      const x2 = toRect.left - canvasRect.left + toRect.width / 2;
      const geom = buildWorkflowBounceGeometry(x1, x2);
      const pathEl = grp.querySelector(".workflow-bounce-path");
      const headEl = grp.querySelector(".workflow-bounce-head");
      const labelEl = grp.querySelector(".workflow-bounce-label");
      if (pathEl) {
        pathEl.setAttribute("d", geom.d);
      }
      if (headEl) {
        headEl.setAttribute("points", geom.headPoints);
      }
      if (labelEl) {
        labelEl.setAttribute("x", geom.labelX);
      }
    }
    if (typeof graphEl.setAttribute === "function") {
      graphEl.setAttribute("data-bounce-aligned", allGroupsAligned ? "1" : "0");
    }
    return allGroupsAligned;
  }

  function scheduleWorkflowBounceAlignment(graphEl) {
    if (
      !graphEl ||
      (graphEl.classList && graphEl.classList.contains("hidden")) ||
      typeof graphEl.querySelector !== "function" ||
      !graphEl.querySelector(".workflow-bounce-svg")
    ) {
      return;
    }
    if (typeof requestAnimationFrame === "function") {
      requestAnimationFrame(() => {
        alignWorkflowBounceSvg(graphEl);
      });
    } else {
      alignWorkflowBounceSvg(graphEl);
    }
  }

  function renderBossWorkflowGraph(graph, detail) {
    const graphEl = ensureBossWorkflowGraphEl();
    if (!graphEl) {
      return;
    }
    const swapChildren =
      typeof replaceNodeChildren === "function"
        ? replaceNodeChildren
        : (target, ...nodes) => {
          if (!target) return;
          if (typeof target.replaceChildren === "function") {
            target.replaceChildren(...nodes);
          } else {
            clearNode(target);
            for (const child of nodes) {
              if (child !== null && child !== undefined) target.appendChild(child);
            }
          }
        };

    const ticketIdKey =
      graph.ticketId !== null && graph.ticketId !== undefined
        ? String(graph.ticketId)
        : graph.ticketKey || "";
    const nextFingerprint = buildWorkflowGraphFingerprint(graph);
    const prevFingerprint =
      typeof graphEl.getAttribute === "function"
        ? graphEl.getAttribute("data-render-fingerprint") || ""
        : "";
    const prevTicketId =
      typeof graphEl.getAttribute === "function"
        ? graphEl.getAttribute("data-rendered-ticket-id") || ""
        : "";
    const isSameTicket = prevTicketId === ticketIdKey;

    graphEl.classList.remove("hidden");

    if (isSameTicket && prevFingerprint === nextFingerprint) {
      if (
        graph.bounces.length > 0 &&
        typeof graphEl.getAttribute === "function" &&
        graphEl.getAttribute("data-bounce-aligned") !== "1"
      ) {
        scheduleWorkflowBounceAlignment(graphEl);
      }
      if (typeof syncCrewElapsedTicker === "function") {
        syncCrewElapsedTicker();
      }
      return;
    }

    const existingRail =
      typeof graphEl.querySelector === "function"
        ? graphEl.querySelector(".workflow-graph-rail")
        : null;
    const prevRailScrollLeft =
      isSameTicket &&
        existingRail &&
        typeof existingRail.scrollLeft === "number" &&
        Number.isFinite(existingRail.scrollLeft)
        ? existingRail.scrollLeft
        : 0;

    // Header row
    const header = el("div", "workflow-graph-header");
    const headerLeft = el("div", "workflow-graph-header-left");
    headerLeft.appendChild(el("span", "workflow-graph-title", "Workflow"));
    const sep = el("span", "workflow-graph-sep", "·");
    sep.setAttribute("aria-hidden", "true");
    headerLeft.appendChild(sep);
    headerLeft.appendChild(el("span", "workflow-graph-meta mono", graph.summary.text));
    header.appendChild(headerLeft);
    if (graph.summary.hasClickableNodes) {
      header.appendChild(el("span", "workflow-graph-hint", "Click node to inspect"));
    }

    // Scrollable rail & canvas
    const rail = el("div", "workflow-graph-rail");
    rail.setAttribute("data-rendered-ticket-id", ticketIdKey);
    const canvas = el("div", "workflow-graph-canvas");
    const track = el("div", "workflow-graph-track");

    const renderNode = (node) => {
      const isClickable = Boolean(node.entryMeta);
      const tagName = isClickable ? "button" : "div";
      const cls = `wf-node crew-step-node is-${node.state}${isClickable ? " is-clickable" : ""}`;
      const nodeEl = el(tagName, cls);
      if (isClickable) {
        nodeEl.type = "button";
        nodeEl.addEventListener("click", () => {
          jumpToBossTimelineEntry(detail, node.entryMeta);
        });
      } else {
        nodeEl.tabIndex = 0;
      }
      nodeEl.setAttribute("data-node-id", node.id);
      nodeEl.setAttribute("data-node-kind", node.kind);
      nodeEl.setAttribute("data-state", node.state);
      if (node.cycle !== null && node.cycle !== undefined) {
        nodeEl.setAttribute("data-cycle", String(node.cycle));
      }
      if (node.state === "active") {
        nodeEl.setAttribute("aria-current", "step");
      }
      const statusLabel = node.durationSec !== undefined && node.durationSec !== null
        ? `${node.statusText} · ${formatCompactElapsed(node.durationSec)}`
        : node.statusText;
      const tipWithDur = node.durationSec !== undefined && node.durationSec !== null
        ? `${node.tooltip}\nDuration: ${formatCompactElapsed(node.durationSec)}`
        : node.tooltip;
      setCustomTooltip(nodeEl, tipWithDur, node.ariaLabel);

      const head = el("span", "wf-node-head");
      const glyph = el("span", "wf-node-glyph", STEPPER_STATE_GLYPHS[node.state] || "○");
      glyph.setAttribute("aria-hidden", "true");
      head.appendChild(glyph);
      head.appendChild(el("span", "wf-node-label", node.label));
      nodeEl.appendChild(head);
      const statusSpan = el("span", "wf-node-status mono", statusLabel);
      if (node.state === "active" && node.liveStartedAt) {
        statusSpan.setAttribute("data-crew-elapsed-run", node.liveStartedAt);
        statusSpan.setAttribute("data-crew-elapsed-prefix", `${node.statusText} · `);
        if (node.tooltip) {
          nodeEl.setAttribute("data-wf-tooltip-base", node.tooltip);
        }
      }
      nodeEl.appendChild(statusSpan);
      return nodeEl;
    };

    const runForGraph = detail ? getEffectiveTicketRun(detail) : null;
    const attachNodeDurations = (nodeObj) => {
      if (!nodeObj || !runForGraph) return;
      const sec = findStageTimingSeconds(runForGraph, nodeObj.kind, nodeObj.cycle);
      if (sec !== null) {
        nodeObj.durationSec = sec;
      }
      if (nodeObj.state === "active") {
        const liveStart =
          (typeof findStageTimingStartedAt === "function"
            ? findStageTimingStartedAt(runForGraph, nodeObj.kind, nodeObj.cycle)
            : null) ||
          (runForGraph.status === "running"
            ? runForGraph.stage_started_at || runForGraph.started_at || null
            : null);
        if (liveStart) {
          nodeObj.liveStartedAt = String(liveStart);
          if (nodeObj.durationSec === undefined || nodeObj.durationSec === null) {
            const liveSec = computeElapsedSeconds(nodeObj.liveStartedAt);
            if (liveSec !== null) {
              nodeObj.durationSec = liveSec;
            }
          }
        }
      }
    };
    for (const n of graph.initialNodes) attachNodeDurations(n);
    for (const c of graph.cycles) {
      attachNodeDurations(c.dev);
      for (const v of c.verifiers) attachNodeDurations(v);
    }
    attachNodeDurations(graph.terminal);

    // Initial nodes (Spec [+ Design])
    for (const initNode of graph.initialNodes) {
      track.appendChild(renderNode(initNode));
      track.appendChild(createWorkflowForwardArrowSvg());
    }

    // Cycle frames (C1..CN)
    const estimatedNodeCenters = Object.create(null);
    let cursorX = graph.initialNodes.length * (68 + 14);
    for (let idx = 0; idx < graph.cycles.length; idx += 1) {
      const cyc = graph.cycles[idx];
      const frameCls = `workflow-cycle-frame${cyc.failed ? " is-failed" : cyc.active ? " is-active" : ""}`;
      const frame = el("div", frameCls);
      frame.setAttribute("data-cycle", String(cyc.cycle));

      const tag = el("span", "workflow-cycle-tag mono", `C${cyc.cycle}`);
      tag.setAttribute("aria-hidden", "true");
      frame.appendChild(tag);

      frame.appendChild(renderNode(cyc.dev));
      estimatedNodeCenters[cyc.dev.id] = cursorX + 6 + 32;

      if (cyc.verifiers.length >= 2) {
        frame.appendChild(createWorkflowForkSvg());
      } else {
        frame.appendChild(createWorkflowForwardArrowSvg());
      }

      const stack = el("div", "workflow-verifiers-stack");
      for (const vNode of cyc.verifiers) {
        stack.appendChild(renderNode(vNode));
        estimatedNodeCenters[vNode.id] = cursorX + 6 + 64 + 18 + 32;
      }
      frame.appendChild(stack);
      track.appendChild(frame);

      cursorX += 156;
      track.appendChild(createWorkflowForwardArrowSvg());
      cursorX += 14;
    }

    // Terminal node
    track.appendChild(renderNode(graph.terminal));
    const estimatedTotalW = Math.max(320, cursorX + 70);
    canvas.appendChild(track);

    // Dedicated bounce-back SVG channel (rendered only when bounces exist)
    if (graph.bounces.length > 0) {
      const lane = el("div", "workflow-bounce-lane");
      const bounceSvg = createWorkflowSvgEl("svg", {
        class: "workflow-bounce-svg",
        height: "24",
        viewBox: `0 0 ${estimatedTotalW} 24`,
        "aria-hidden": "true",
        focusable: "false",
      });
      for (const bounce of graph.bounces) {
        const x1 = estimatedNodeCenters[bounce.fromNodeId] || 180;
        const x2 = estimatedNodeCenters[bounce.toNodeId] || x1 + 80;
        const geom = buildWorkflowBounceGeometry(x1, x2);
        const grp = createWorkflowSvgEl("g", {
          class: "workflow-bounce-group",
          "data-bounce-id": bounce.id,
          "data-from-cycle": String(bounce.fromCycle),
          "data-to-cycle": String(bounce.toCycle),
          "data-from-node": bounce.fromNodeId,
          "data-to-node": bounce.toNodeId,
        });
        grp.appendChild(
          createWorkflowSvgEl("path", {
            class: "workflow-bounce-path",
            d: geom.d,
          })
        );
        grp.appendChild(
          createWorkflowSvgEl("polygon", {
            class: "workflow-bounce-head",
            points: geom.headPoints,
          })
        );
        const labelEl = createWorkflowSvgEl("text", {
          class: "workflow-bounce-label",
          x: geom.labelX,
          y: "22",
        });
        labelEl.textContent = bounce.shortLabel;
        grp.appendChild(labelEl);
        bounceSvg.appendChild(grp);
      }
      lane.appendChild(bounceSvg);
      canvas.appendChild(lane);
    }

    rail.appendChild(canvas);
    swapChildren(graphEl, header, rail);
    graphEl.setAttribute("data-render-fingerprint", nextFingerprint);
    graphEl.setAttribute("data-rendered-ticket-id", ticketIdKey);
    graphEl.setAttribute("data-bounce-aligned", graph.bounces.length > 0 ? "0" : "1");

    if (isSameTicket && prevRailScrollLeft > 0) {
      rail.scrollLeft = prevRailScrollLeft;
    } else if (!isSameTicket) {
      rail.scrollLeft = 0;
    }

    if (graph.bounces.length > 0) {
      scheduleWorkflowBounceAlignment(graphEl);
    }
    if (typeof syncCrewElapsedTicker === "function") {
      syncCrewElapsedTicker();
    }
  }

  function renderBossCrewStepper(ticketRun, detailOverride) {
    if (!els.bossCrewStepper || !els.bossCrewStepperList) {
      return;
    }
    const swapChildren =
      typeof replaceNodeChildren === "function"
        ? replaceNodeChildren
        : (target, ...nodes) => {
          if (!target) return;
          if (typeof target.replaceChildren === "function") {
            target.replaceChildren(...nodes);
          } else {
            clearNode(target);
            for (const child of nodes) {
              if (child !== null && child !== undefined) target.appendChild(child);
            }
          }
        };

    const resolvedDetail =
      detailOverride !== undefined
        ? detailOverride
        : state.bossWorkflowActiveDetail !== undefined
          ? state.bossWorkflowActiveDetail
          : state.selectedBossTicketDetail;

    const clearWorkflowGraph = () => {
      const graphEl = els.bossWorkflowGraph || document.getElementById("boss-workflow-graph");
      if (graphEl) {
        swapChildren(graphEl);
        graphEl.classList.add("hidden");
        if (typeof graphEl.removeAttribute === "function") {
          graphEl.removeAttribute("data-render-fingerprint");
          graphEl.removeAttribute("data-rendered-ticket-id");
          graphEl.removeAttribute("data-bounce-aligned");
        }
      }
    };

    const researchMode = Boolean(
      (ticketRun && isResearchRun(ticketRun)) ||
      (resolvedDetail && isResearchProject(resolvedDetail.project))
    );

    const populateLegacyStepperList = (run, isResearch, isHiddenCompat) => {
      if (!run) {
        swapChildren(els.bossCrewStepperList);
        els.bossCrewStepperList.classList.remove("is-research");
        return;
      }
      els.bossCrewStepperList.classList.toggle("is-research", isResearch);
      const steps = computeCrewPipelineSteps(run);
      const stepFrag =
        typeof document.createDocumentFragment === "function"
          ? document.createDocumentFragment()
          : null;
      const stepNodes = [];
      for (const step of steps) {
        const li = el("li", `crew-step is-${step.state}`);
        li.setAttribute("data-step", step.key);
        li.setAttribute("data-state", step.state);
        li.setAttribute("aria-label", `${step.title}: ${step.state} (${step.sub})`);
        if (!isHiddenCompat && step.state === "active") {
          li.setAttribute("aria-current", "step");
        }
        if (!isHiddenCompat) {
          const tooltip = formatStageTooltip(step.entries);
          if (tooltip) {
            setCustomTooltip(li, tooltip, `${step.title}: ${step.state} (${step.sub})`);
            li.tabIndex = 0;
          } else {
            setCustomTooltip(li, "");
          }
        }

        const head = el("div", "crew-step-head");
        const glyph = el("span", "crew-step-glyph", STEPPER_STATE_GLYPHS[step.state] || "○");
        glyph.setAttribute("aria-hidden", "true");
        head.appendChild(glyph);
        head.appendChild(el("span", "crew-step-title", step.title));
        li.appendChild(head);
        li.appendChild(el("span", "crew-step-sub mono", step.sub));

        if (stepFrag) {
          stepFrag.appendChild(li);
        } else {
          stepNodes.push(li);
        }
      }
      if (stepFrag) {
        swapChildren(els.bossCrewStepperList, stepFrag);
      } else {
        swapChildren(els.bossCrewStepperList, ...stepNodes);
      }
    };

    if (!researchMode) {
      const graph = deriveBossWorkflowGraph(resolvedDetail, ticketRun);
      if (!graph) {
        swapChildren(els.bossCrewStepperList);
        els.bossCrewStepperList.classList.remove("is-research");
        els.bossCrewStepperList.classList.remove("hidden");
        if (typeof els.bossCrewStepperList.removeAttribute === "function") {
          els.bossCrewStepperList.removeAttribute("aria-hidden");
        }
        clearWorkflowGraph();
        els.bossCrewStepper.classList.remove("is-workflow-graph");
        els.bossCrewStepper.classList.add("hidden");
        return;
      }
      populateLegacyStepperList(ticketRun, false, true);
      els.bossCrewStepperList.classList.add("hidden");
      els.bossCrewStepperList.setAttribute("aria-hidden", "true");
      els.bossCrewStepper.classList.remove("hidden");
      els.bossCrewStepper.classList.add("is-workflow-graph");
      renderBossWorkflowGraph(graph, resolvedDetail);
      return;
    }

    clearWorkflowGraph();
    els.bossCrewStepper.classList.remove("is-workflow-graph");
    if (!ticketRun) {
      swapChildren(els.bossCrewStepperList);
      els.bossCrewStepper.classList.add("hidden");
      els.bossCrewStepperList.classList.remove("is-research");
      els.bossCrewStepperList.classList.remove("hidden");
      if (typeof els.bossCrewStepperList.removeAttribute === "function") {
        els.bossCrewStepperList.removeAttribute("aria-hidden");
      }
      return;
    }

    els.bossCrewStepper.classList.remove("hidden");
    els.bossCrewStepperList.classList.remove("hidden");
    if (typeof els.bossCrewStepperList.removeAttribute === "function") {
      els.bossCrewStepperList.removeAttribute("aria-hidden");
    }
    populateLegacyStepperList(ticketRun, true, false);
  }

  const BOSS_FRICTION_CLAMP_CHARS = 150;
  const BOSS_FRICTION_CLAMP_LINES = 2;
  const BOSS_SPOTLIGHT_HIGHLIGHT_MS = 2600;
  const BOSS_SPOTLIGHT_HEADLINE_MAX_CHARS = 85;
  const MAX_FRICTION_FALLBACK_CHARS = 1000;
  const REOPEN_STATUS_CHANGE_RE =
    /\bfrom\s+`?done`?\s+to\s+`?(?:open|in[_ ]progress)`?\b|\b`?done`?\s*(?:->|→)\s*`?(?:open|in[_ ]progress)`?\b/i;
  const REPORT_VERDICT_LINE_RE =
    /^(?:overall\s+|final\s+)?verdict\s*:\s*(?:(?:overall\s+|final\s+)?verdict\s*:\s*)?(pass|fail)\b/i;
  const REPORT_VERDICT_TABLE_RE = /^\|\s*(?:overall\s+|final\s+)?verdict\s*\|\s*(pass|fail)\b/i;
  const REPORT_VERDICT_HEADING_ONLY_RE = /^(?:overall\s+|final\s+)?verdict\s*:?$/i;
  const REPORT_CYCLE_FIELD_RE = /^(?:[-*+]\s+)?cycle\s*:\s*(?:cycle\s+)?(\d+)\b/i;
  const REPORT_CYCLE_HEADING_RE = /\b(?:cycle\s+|c)(\d+)\b/i;
  const SPOTLIGHT_NON_BLOCKING_RE =
    /\b(?:non[- ]?blocking|optional|advisory|nice[- ]?to[- ]?have|nit(?:pick)?s?)\b/i;
  const SPOTLIGHT_DEFECT_HEADING_RE =
    /^(?:(?:UI-)?DEF-\d+|UI-\d+|Defect(?:\s+#?\d+|\s*\([^)]*\)|\s*[:—–-])|Probe\s+\d+[^\n]*\b(?:DEFECT|FAIL(?:ED)?)\b)/i;
  const SPOTLIGHT_DEFECT_LIST_RE =
    /^(?:(?:UI-)?DEF-\d+|UI-\d+|Defect(?:\s+#?\d+|\s*\([^)]*\)|\s*[:—–-])|Blocker(?:\s+#?\d+|\s*\([^)]*\)|\s*[:—–-])|Probe\s+\d+[^\n]*\b(?:DEFECT|FAIL(?:ED)?)\b)/i;
  const SPOTLIGHT_FAILING_AC_LIST_RE = /^(?:AC|DES)-\d+\b[^\n]*?\bFAIL\b/i;
  const SPOTLIGHT_SEVERITY_PAREN_RE =
    /\s*\((?:blocking|blocker|critical|high|medium|major|severity\s*:[^)]*|fail(?:ed)?|defect)(?:\s*[—–-]\s*[^)]*)?\)/gi;
  const MERGE_CONFLICT_COMMENT_RE =
    /merge\s+conflict|non-tiny\s+merge\s+conflict|post-rebase\s+check\s+failed|git\s+rebase\s+--abort/i;
  const MERGE_CONFLICT_BOILERPLATE_RE =
    /\bmain\b[^\n]*\buntouched\b|\breopen\s+the\s+ticket\b|\bgit\s+rebase\s+--abort\b/i;
  const MERGE_CONFLICT_HEADING_RE = /^merge\s+conflict\s+needs\s+your\s+review\b.*:?$/i;
  const OPAQUE_MERGE_CONFLICT_SUMMARY_RE = /^Aborted:\s*MERGE-CONFLICT\b/i;
  const MERGE_CONFLICT_DEFAULT_FALLBACK =
    "Merge conflict while rebasing onto main — review branch and ticket comments before rerunning.";
  const FRICTION_TECH_TOKEN_RE =
    /uv run (?:pytest|ruff format --check|ruff format|ruff check|ruff|[A-Za-z0-9_.-]+)|\bgit\s+(?:rebase|merge|checkout|cherry-pick|reset|status)(?:\s+--?[A-Za-z0-9-]+)*|Cache-Control:\s*no-cache|\b(?:feat|fix|task|chore|bugfix|hotfix|refactor)\/[A-Za-z0-9_.-]+|\b[A-Z][A-Z0-9_]{2,}=\/[A-Za-z0-9_./:-]+|\/(?:api|static|home|tmp|var|etc|usr|opt)\/[A-Za-z0-9_./?=&%:-]+|(?:\.agent-board|src|tests|docs|scripts)\/[A-Za-z0-9_./-]+|\b[A-Za-z0-9_][A-Za-z0-9_.-]*\.(?:py|js|mjs|cjs|ts|tsx|jsx|html|css|scss|json|jsonl|toml|yaml|yml|md|sh|sql|txt|cfg|ini|lock)\b|\bTKT-\d+\b|\b(?=[0-9a-f]{7}\b)(?=[0-9a-f]*[0-9])(?=[0-9a-f]*[a-f])[0-9a-f]{7}\b/g;

  function appendFrictionTokenChips(fragment, plainSegment) {
    if (!plainSegment) {
      return;
    }
    FRICTION_TECH_TOKEN_RE.lastIndex = 0;
    let lastIdx = 0;
    let match = FRICTION_TECH_TOKEN_RE.exec(plainSegment);
    while (match !== null) {
      const startIdx = match.index;
      const rawMatch = match[0];
      if (startIdx > lastIdx) {
        fragment.appendChild(document.createTextNode(plainSegment.slice(lastIdx, startIdx)));
      }
      let tokenText = rawMatch;
      let trailingDots = "";
      while (tokenText.endsWith(".")) {
        trailingDots += ".";
        tokenText = tokenText.slice(0, -1);
      }
      if (tokenText) {
        const prevChar = startIdx > 0 ? plainSegment[startIdx - 1] : "";
        if (RUN_NOTE_TICKET_RE.test(tokenText)) {
          fragment.appendChild(el("code", "note-token note-token-ticket", tokenText));
        } else if (RUN_NOTE_SHA_RE.test(tokenText)) {
          const isBlockedSha =
            prevChar === "#" || prevChar === "/" || prevChar === "-" || prevChar === "_";
          if (isBlockedSha) {
            fragment.appendChild(document.createTextNode(tokenText));
          } else {
            fragment.appendChild(el("code", "note-token note-token-sha", tokenText));
          }
        } else {
          fragment.appendChild(el("code", "md-inline-code", tokenText));
        }
      }
      if (trailingDots) {
        fragment.appendChild(document.createTextNode(trailingDots));
      }
      lastIdx = startIdx + rawMatch.length;
      match = FRICTION_TECH_TOKEN_RE.exec(plainSegment);
    }
    if (lastIdx < plainSegment.length) {
      fragment.appendChild(document.createTextNode(plainSegment.slice(lastIdx)));
    }
  }

  function renderBossFrictionTokens(text) {
    const fragment = document.createDocumentFragment();
    if (!text) {
      return fragment;
    }
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    let plainStart = 0;
    let i = 0;

    while (i < text.length) {
      if (text[i] === "`") {
        let runEnd = i + 1;
        while (runEnd < text.length && text[runEnd] === "`") {
          runEnd += 1;
        }
        const tickLen = runEnd - i;
        const closePos = findNextBacktickRun(runsByLen, tickLen, runEnd);
        if (closePos !== -1) {
          if (i > plainStart) {
            appendFrictionTokenChips(fragment, text.slice(plainStart, i));
          }
          let codeText = text.slice(runEnd, closePos);
          if (
            codeText.length >= 2 &&
            codeText.startsWith(" ") &&
            codeText.endsWith(" ") &&
            codeText.trim().length > 0
          ) {
            codeText = codeText.slice(1, -1);
          }
          fragment.appendChild(el("code", "md-inline-code", codeText));
          i = closePos + tickLen;
          plainStart = i;
          continue;
        }
        i = runEnd;
        continue;
      }
      i += 1;
    }

    if (plainStart < text.length) {
      appendFrictionTokenChips(fragment, text.slice(plainStart));
    }
    return fragment;
  }

  function cleanMergeConflictCommentLine(rawLine) {
    let line = String(rawLine || "").trim();
    if (!line) {
      return "";
    }
    line = line
      .replace(/^#{1,6}\s+/, "")
      .replace(/^>\s*/, "")
      .replace(/^(?:[-*+]|\d+\.)\s+/, "")
      .trim();
    line = line
      .replace(/\*\*([^*]+)\*\*/g, "$1")
      .replace(/^\*\*|\*\*$/g, "")
      .replace(/\s+/g, " ")
      .trim();
    return line;
  }

  function extractMergeConflictFallbackFromContext(detail) {
    if (!detail || !Array.isArray(detail.context) || detail.context.length === 0) {
      return "";
    }
    for (let idx = detail.context.length - 1; idx >= 0; idx -= 1) {
      const entry = detail.context[idx];
      if (!entry || typeof entry !== "object") {
        continue;
      }
      const role = String(entry.role || "").trim().toLowerCase();
      const kind = String(entry.kind || "").trim().toLowerCase();
      if (role !== "boss" || kind !== "comment") {
        continue;
      }
      const content = typeof entry.content === "string" ? entry.content : "";
      if (!content || !MERGE_CONFLICT_COMMENT_RE.test(content)) {
        continue;
      }

      const lines = content.replace(/\r\n?/g, "\n").split("\n");
      const substantiveLines = [];
      let fallbackHeading = "";
      for (const rawLine of lines) {
        const cleaned = cleanMergeConflictCommentLine(rawLine);
        if (!cleaned) {
          continue;
        }
        if (MERGE_CONFLICT_BOILERPLATE_RE.test(cleaned)) {
          continue;
        }
        if (MERGE_CONFLICT_HEADING_RE.test(cleaned)) {
          if (!fallbackHeading) {
            fallbackHeading = cleaned.replace(/:+$/, "").trim();
          }
          continue;
        }
        substantiveLines.push(cleaned);
      }

      let extracted =
        substantiveLines.length > 0 ? substantiveLines.join(" ") : fallbackHeading;
      extracted = extracted.replace(/\s+/g, " ").trim();
      if (!extracted) {
        continue;
      }
      if (extracted.length > MAX_FRICTION_FALLBACK_CHARS) {
        extracted = `${extracted.slice(0, MAX_FRICTION_FALLBACK_CHARS - 1).trimEnd()}…`;
      }
      return extracted;
    }
    return "";
  }

  function getBossContextEntryKey(detailId, entry, contextIdx) {
    const entryIdPart =
      entry && entry.id !== null && entry.id !== undefined ? entry.id : contextIdx;
    const createdPart = entry && entry.created_at ? entry.created_at : "";
    return `ticket-msg|${detailId}|${entryIdPart}|${createdPart}`;
  }

  function stripMarkdownBoldMarkers(text) {
    return String(text || "")
      .replace(/\*\*([^*]+)\*\*/g, "$1")
      .replace(/^\*\*|\*\*$/g, "");
  }

  function getCurrentRunContextEntries(detail) {
    if (!detail || !Array.isArray(detail.context) || detail.context.length === 0) {
      return [];
    }
    let reopenBoundaryIdx = -1;
    for (let idx = detail.context.length - 1; idx >= 0; idx -= 1) {
      const entry = detail.context[idx];
      if (!entry || typeof entry !== "object") {
        continue;
      }
      const kind = String(entry.kind || "").trim().toLowerCase();
      if (kind !== "status_change") {
        continue;
      }
      const content = typeof entry.content === "string" ? entry.content : "";
      if (REOPEN_STATUS_CHANGE_RE.test(content)) {
        reopenBoundaryIdx = idx;
        break;
      }
    }
    const scoped = [];
    for (let idx = reopenBoundaryIdx + 1; idx < detail.context.length; idx += 1) {
      const entry = detail.context[idx];
      if (entry && typeof entry === "object") {
        scoped.push({ entry, contextIndex: idx });
      }
    }
    return scoped;
  }

