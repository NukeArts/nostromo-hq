  function parseReportVerdict(content) {
    if (typeof content !== "string" || !content.trim()) {
      return null;
    }
    const lines = content.replace(/\r\n?/g, "\n").split("\n");
    let inCodeFence = false;
    let expectVerdictNextLine = false;
    let tableVerdict = null;

    for (const rawLine of lines) {
      const trimmed = rawLine.trim();
      if (/^(?:`{3,}|~{3,})/.test(trimmed)) {
        inCodeFence = !inCodeFence;
        continue;
      }
      if (inCodeFence || !trimmed) {
        continue;
      }

      const normalizedForVerdict = trimmed
        .replace(/^#{1,6}\s+/, "")
        .replace(/^>\s*/, "")
        .replace(/^(?:[-*+]|\d+\.)\s+/, "")
        .replace(/[*_`]/g, "")
        .replace(/\s+/g, " ")
        .trim();

      if (expectVerdictNextLine) {
        expectVerdictNextLine = false;
        const nextMatch = /^(?:verdict\s*:\s*)?(pass|fail)\b/i.exec(normalizedForVerdict);
        if (nextMatch) {
          return nextMatch[1].toLowerCase();
        }
      }

      const lineMatch = REPORT_VERDICT_LINE_RE.exec(normalizedForVerdict);
      if (lineMatch) {
        return lineMatch[1].toLowerCase();
      }

      if (REPORT_VERDICT_HEADING_ONLY_RE.test(normalizedForVerdict)) {
        expectVerdictNextLine = true;
        continue;
      }

      if (tableVerdict === null && trimmed.startsWith("|")) {
        const cleanedTableLine = trimmed.replace(/[*_`]/g, "");
        const tableMatch = REPORT_VERDICT_TABLE_RE.exec(cleanedTableLine);
        if (tableMatch) {
          tableVerdict = tableMatch[1].toLowerCase();
        }
      }
    }
    return tableVerdict;
  }

  function parseReportCycleNumber(content) {
    if (typeof content !== "string" || !content.trim()) {
      return null;
    }
    const lines = content.replace(/\r\n?/g, "\n").split("\n");
    let inCodeFence = false;
    let inspectedLines = 0;

    for (const rawLine of lines) {
      const trimmed = rawLine.trim();
      if (/^(?:`{3,}|~{3,})/.test(trimmed)) {
        inCodeFence = !inCodeFence;
        continue;
      }
      if (inCodeFence || !trimmed) {
        continue;
      }
      inspectedLines += 1;
      if (inspectedLines > 15) {
        break;
      }
      const noBold = stripMarkdownBoldMarkers(trimmed).replace(/[*`]/g, "").trim();
      const fieldMatch = REPORT_CYCLE_FIELD_RE.exec(noBold);
      if (fieldMatch) {
        const parsed = Number.parseInt(fieldMatch[1], 10);
        if (Number.isInteger(parsed) && parsed >= 1) {
          return parsed;
        }
      }
      if (inspectedLines <= 5 && /^#{1,3}\s+/.test(trimmed)) {
        const headingText = noBold.replace(/^#{1,3}\s+/, "").trim();
        const headingMatch = REPORT_CYCLE_HEADING_RE.exec(headingText);
        if (headingMatch) {
          const parsed = Number.parseInt(headingMatch[1], 10);
          if (Number.isInteger(parsed) && parsed >= 1) {
            return parsed;
          }
        }
      }
    }
    return null;
  }

  function truncateSpotlightHeadline(text, maxChars = BOSS_SPOTLIGHT_HEADLINE_MAX_CHARS) {
    const clean = String(text || "").replace(/\s+/g, " ").trim();
    if (!clean || clean.length <= maxChars) {
      return clean;
    }
    let slice = clean.slice(0, maxChars - 1);
    const lastSpace = slice.lastIndexOf(" ");
    if (lastSpace >= Math.floor(maxChars * 0.55)) {
      slice = slice.slice(0, lastSpace);
    }
    slice = slice.replace(/[,;:\-—–(\s]+$/, "").trimEnd();
    const tickCount = (slice.match(/`/g) || []).length;
    if (tickCount % 2 === 1) {
      const lastTick = slice.lastIndexOf("`");
      if (lastTick > 0) {
        const beforeTick = slice.slice(0, lastTick).replace(/[,;:\-—–(\s]+$/, "").trimEnd();
        if (beforeTick.length >= Math.floor(maxChars * 0.4)) {
          slice = beforeTick;
        } else {
          slice = slice.replace(/`([^`]*)$/, "$1").trimEnd();
        }
      }
    }
    return `${slice}…`;
  }

  function cleanSpotlightHeadline(rawLine) {
    let line = String(rawLine || "").trim();
    if (!line) {
      return "";
    }
    line = line
      .replace(/^#{1,6}\s+/, "")
      .replace(/^>\s*/, "")
      .replace(/^(?:[-*+]|\d+\.)\s+/, "")
      .trim();
    line = stripMarkdownBoldMarkers(line);
    line = line.replace(SPOTLIGHT_SEVERITY_PAREN_RE, "");
    line = line
      .replace(/\s*:\s*:/g, ":")
      .replace(/\s+:/g, ":")
      .replace(/^[:—–-]+\s*/, "")
      .replace(/\s+/g, " ")
      .trim();
    return truncateSpotlightHeadline(line, BOSS_SPOTLIGHT_HEADLINE_MAX_CHARS);
  }

  function extractTopDefectHeadline(content) {
    if (typeof content !== "string" || !content.trim()) {
      return "";
    }
    const lines = content.replace(/\r\n?/g, "\n").split("\n");
    let inCodeFence = false;
    let nonBlockingHeadingLevel = null;
    let tier1 = "";
    let tier2 = "";
    let tier3 = "";

    for (const rawLine of lines) {
      const trimmed = rawLine.trim();
      if (/^(?:`{3,}|~{3,})/.test(trimmed)) {
        inCodeFence = !inCodeFence;
        continue;
      }
      if (inCodeFence || !trimmed) {
        continue;
      }

      const headingMatch = /^(#{1,6})\s+(.+)$/.exec(trimmed);
      if (headingMatch) {
        const level = headingMatch[1].length;
        const headingBody = stripMarkdownBoldMarkers(headingMatch[2].trim())
          .replace(/^\d+\.\s+/, "")
          .trim();
        const isNonBlockingHeading = SPOTLIGHT_NON_BLOCKING_RE.test(headingBody);

        if (nonBlockingHeadingLevel !== null && level <= nonBlockingHeadingLevel) {
          nonBlockingHeadingLevel = null;
        }
        if (isNonBlockingHeading) {
          if (nonBlockingHeadingLevel === null || level < nonBlockingHeadingLevel) {
            nonBlockingHeadingLevel = level;
          }
          continue;
        }
        if (nonBlockingHeadingLevel !== null) {
          continue;
        }

        if (!tier1 && level >= 2 && SPOTLIGHT_DEFECT_HEADING_RE.test(headingBody)) {
          const cleaned = cleanSpotlightHeadline(headingBody);
          if (cleaned) {
            tier1 = cleaned;
            break;
          }
        }
        continue;
      }

      if (nonBlockingHeadingLevel !== null) {
        continue;
      }

      const listMatch = /^(?:[-*+]|\d+\.)\s+(.+)$/.exec(trimmed);
      if (listMatch) {
        const itemBody = stripMarkdownBoldMarkers(listMatch[1].trim()).trim();
        if (SPOTLIGHT_NON_BLOCKING_RE.test(itemBody)) {
          continue;
        }
        if (!tier2 && SPOTLIGHT_DEFECT_LIST_RE.test(itemBody)) {
          const cleaned = cleanSpotlightHeadline(itemBody);
          if (cleaned) {
            tier2 = cleaned;
          }
          continue;
        }
        if (!tier3 && SPOTLIGHT_FAILING_AC_LIST_RE.test(itemBody)) {
          const passIdx = itemBody.search(/\bPASS\b/i);
          const failIdx = itemBody.search(/\bFAIL\b/i);
          if (passIdx === -1 || failIdx < passIdx) {
            const cleaned = cleanSpotlightHeadline(itemBody);
            if (cleaned) {
              tier3 = cleaned;
            }
          }
        }
        continue;
      }

      if (!tier3 && trimmed.startsWith("|") && trimmed.endsWith("|")) {
        const rawCells = trimmed
          .slice(1, -1)
          .split("|")
          .map((cell) => stripMarkdownBoldMarkers(cell.trim()).trim());
        if (
          rawCells.length >= 2 &&
          !rawCells.every((cell) => /^:?-{2,}:?$/.test(cell)) &&
          !SPOTLIGHT_NON_BLOCKING_RE.test(rawCells.join(" "))
        ) {
          const failCellIdx = rawCells.findIndex((cell, idx) => idx > 0 && /^FAIL\b/i.test(cell));
          const hasEarlierPass =
            failCellIdx > 1 &&
            rawCells.slice(1, failCellIdx).some((cell) => /^PASS\b/i.test(cell));
          const subjectCell = rawCells[0];
          if (
            failCellIdx !== -1 &&
            !hasEarlierPass &&
            subjectCell &&
            !/^(?:ac|criterion|check|probe|item|id|gate|requirement)$/i.test(subjectCell)
          ) {
            const failRest = rawCells[failCellIdx]
              .replace(/^FAIL\b(?:\s*[:—–-]\s*)?/i, "")
              .replace(/^\((.+)\)$/, "$1")
              .trim();
            const extraNotes = rawCells
              .slice(failCellIdx + 1)
              .filter((cell) => cell && cell !== "—" && cell !== "-")
              .join(" — ");
            const detailPart = extraNotes || failRest;
            const candidate = detailPart ? `${subjectCell}: ${detailPart}` : `${subjectCell}: FAIL`;
            const cleaned = cleanSpotlightHeadline(candidate);
            if (cleaned) {
              tier3 = cleaned;
            }
          }
        }
      }
    }

    return tier1 || tier2 || tier3 || "";
  }

  function findLatestScopedReports(scopedEntries, skipUi) {
    let latestQa = null;
    let latestUi = null;

    for (let i = scopedEntries.length - 1; i >= 0; i -= 1) {
      const item = scopedEntries[i];
      const kind = String(item.entry.kind || "").trim().toLowerCase();
      if (!latestQa && kind === "qa_report") {
        const content = typeof item.entry.content === "string" ? item.entry.content : "";
        latestQa = {
          gate: "qa",
          entry: item.entry,
          contextIndex: item.contextIndex,
          verdict: parseReportVerdict(content),
          cycle: parseReportCycleNumber(content),
        };
      } else if (!skipUi && !latestUi && kind === "ui_grade") {
        const content = typeof item.entry.content === "string" ? item.entry.content : "";
        latestUi = {
          gate: "ui",
          entry: item.entry,
          contextIndex: item.contextIndex,
          verdict: parseReportVerdict(content),
          cycle: parseReportCycleNumber(content),
        };
      }
      if (latestQa && (skipUi || latestUi)) {
        break;
      }
    }
    return { latestQa, latestUi };
  }

  function shouldDismissFixLoopSpotlight(ticketRun, detail, currentCycle, latestReports) {
    const detailStatus = String((detail && detail.status) || "").trim().toLowerCase();
    if (detailStatus === "done") {
      return true;
    }
    if (!ticketRun || ticketRun.status === "succeeded") {
      return true;
    }

    const stageUpper = String(ticketRun.current_stage || "").trim().toUpperCase();
    if (stageUpper === "BOSS-SHIP" || stageUpper === "DONE") {
      return true;
    }

    if (
      Array.isArray(ticketRun.active_roles) &&
      ticketRun.active_roles.some((role) => String(role || "").trim().toLowerCase() === "boss")
    ) {
      return true;
    }

    const verifyStepsForCycle = Array.isArray(ticketRun.stage_history)
      ? ticketRun.stage_history.filter(
        (step) =>
          step &&
          String(step.step || "").trim().toLowerCase() === "verify" &&
          Number(step.cycle) === currentCycle
      )
      : [];
    if (
      verifyStepsForCycle.length > 0 &&
      verifyStepsForCycle.every((step) => {
        const stepStatus = String(step.status || "").trim().toLowerCase();
        const stepVerdict = String(step.verdict || "").trim().toLowerCase();
        return stepStatus === "passed" && stepVerdict !== "fail";
      })
    ) {
      return true;
    }

    const skipUi = ticketRun.skip_ui === true;
    const qaPassedCurrent = Boolean(
      latestReports.latestQa &&
      latestReports.latestQa.verdict === "pass" &&
      latestReports.latestQa.cycle === currentCycle
    );
    const uiPassedCurrent = Boolean(
      latestReports.latestUi &&
      latestReports.latestUi.verdict === "pass" &&
      latestReports.latestUi.cycle === currentCycle
    );
    if (skipUi && qaPassedCurrent) {
      return true;
    }
    if (!skipUi && qaPassedCurrent && uiPassedCurrent) {
      return true;
    }

    return false;
  }

  function buildBossFixLoopSpotlight(ticketRun, detail) {
    if (
      !ticketRun ||
      ticketRun.status !== "running" ||
      !Number.isInteger(ticketRun.current_cycle) ||
      ticketRun.current_cycle < 2
    ) {
      return null;
    }

    const currentCycle = ticketRun.current_cycle;
    const prevCycle = currentCycle - 1;
    const skipUi = ticketRun.skip_ui === true;
    const scopedEntries = getCurrentRunContextEntries(detail);
    const latestReports = findLatestScopedReports(scopedEntries, skipUi);

    if (shouldDismissFixLoopSpotlight(ticketRun, detail, currentCycle, latestReports)) {
      return null;
    }

    const qaFailed = Boolean(latestReports.latestQa && latestReports.latestQa.verdict === "fail");
    const qaPassed = Boolean(latestReports.latestQa && latestReports.latestQa.verdict === "pass");
    const uiFailed = Boolean(
      !skipUi && latestReports.latestUi && latestReports.latestUi.verdict === "fail"
    );
    const uiPassed = Boolean(
      !skipUi && latestReports.latestUi && latestReports.latestUi.verdict === "pass"
    );

    const qaHeadline = qaFailed ? extractTopDefectHeadline(latestReports.latestQa.entry.content) : "";
    const uiHeadline = uiFailed ? extractTopDefectHeadline(latestReports.latestUi.entry.content) : "";

    let summary = `Looping to Cycle ${currentCycle} after Cycle ${prevCycle} review`;
    if (qaFailed && uiFailed) {
      if (qaHeadline && uiHeadline) {
        summary = `QA C${prevCycle} Fail: ${qaHeadline} · UI Grader C${prevCycle} Fail: ${uiHeadline}`;
      } else if (qaHeadline) {
        summary = `QA C${prevCycle} Fail: ${qaHeadline} · UI Grader C${prevCycle}: Fail`;
      } else if (uiHeadline) {
        summary = `UI Grader C${prevCycle} Fail: ${uiHeadline} · QA C${prevCycle}: Fail`;
      }
    } else if (qaFailed && qaHeadline) {
      summary = uiPassed
        ? `QA C${prevCycle} Fail: ${qaHeadline} · UI Grader C${prevCycle}: Pass`
        : `QA C${prevCycle} Fail: ${qaHeadline}`;
    } else if (uiFailed && uiHeadline) {
      summary = qaPassed
        ? `UI Grader C${prevCycle} Fail: ${uiHeadline} · QA C${prevCycle}: Pass`
        : `UI Grader C${prevCycle} Fail: ${uiHeadline}`;
    }

    const jumpTargets = [];
    if (qaFailed && uiFailed) {
      jumpTargets.push({
        label: "View QA Report",
        ariaLabel: `View Cycle ${prevCycle} QA Report in Full Timeline`,
        gate: "qa",
        entryMeta: latestReports.latestQa,
      });
      jumpTargets.push({
        label: "View UI Grade",
        ariaLabel: `View Cycle ${prevCycle} UI Grade in Full Timeline`,
        gate: "ui",
        entryMeta: latestReports.latestUi,
      });
    } else if (qaFailed) {
      jumpTargets.push({
        label: `View C${prevCycle} Report`,
        ariaLabel: `View Cycle ${prevCycle} QA Report in Full Timeline`,
        gate: "qa",
        entryMeta: latestReports.latestQa,
      });
    } else if (uiFailed) {
      jumpTargets.push({
        label: `View C${prevCycle} Report`,
        ariaLabel: `View Cycle ${prevCycle} UI Grade in Full Timeline`,
        gate: "ui",
        entryMeta: latestReports.latestUi,
      });
    }

    return {
      currentCycle,
      prevCycle,
      label: `Fix Cycle ${currentCycle}`,
      summary,
      jumpTargets,
    };
  }

  function clearBossSpotlightHighlight() {
    if (state.bossSpotlightHighlightTimerId !== null) {
      clearTimeout(state.bossSpotlightHighlightTimerId);
      state.bossSpotlightHighlightTimerId = null;
    }
    state.bossSpotlightHighlightKey = null;
    state.bossSpotlightHighlightTicketId = null;
    if (els.bossDialogueThread && els.bossDialogueThread.children) {
      for (const child of Array.from(els.bossDialogueThread.children)) {
        if (child && child.classList) {
          child.classList.remove("is-spotlight-target");
        }
      }
    }
  }

  function jumpToBossTimelineEntry(detail, entryMeta) {
    const activeDetail =
      state.selectedBossTicketDetail &&
        detail &&
        String(state.selectedBossTicketDetail.id) === String(detail.id)
        ? state.selectedBossTicketDetail
        : detail;
    if (!activeDetail || !entryMeta || !entryMeta.entry) {
      return;
    }

    const allEntries = Array.isArray(activeDetail.context) ? activeDetail.context : [];
    let targetIdx =
      Number.isInteger(entryMeta.contextIndex) &&
        entryMeta.contextIndex >= 0 &&
        entryMeta.contextIndex < allEntries.length
        ? entryMeta.contextIndex
        : -1;
    if (
      entryMeta.entry.id !== null &&
      entryMeta.entry.id !== undefined &&
      (targetIdx === -1 || !allEntries[targetIdx] || allEntries[targetIdx].id !== entryMeta.entry.id)
    ) {
      targetIdx = allEntries.findIndex((item) => item && item.id === entryMeta.entry.id);
    }
    if (targetIdx === -1) {
      return;
    }

    const targetEntry = allEntries[targetIdx];
    const targetKey = getBossContextEntryKey(activeDetail.id, targetEntry, targetIdx);

    state.bossDialogueMode = "all";
    if (
      allEntries.length > DEFAULT_BOSS_DIALOGUE_LIMIT &&
      targetIdx < allEntries.length - DEFAULT_BOSS_DIALOGUE_LIMIT
    ) {
      state.bossThreadExpanded[activeDetail.id] = true;
    }
    setNoteExpanded(targetKey, true);
    clearBossSpotlightHighlight();
    state.bossDialoguePendingScrollBehavior = { type: "spotlight" };
    renderBossTicketDetail(activeDetail);

    if (!els.bossDialogueThread || !els.bossDialogueThread.children) {
      return;
    }
    const targetLi = Array.from(els.bossDialogueThread.children).find(
      (node) =>
        node &&
        typeof node.getAttribute === "function" &&
        node.getAttribute("data-context-entry-key") === targetKey
    );
    if (!targetLi) {
      return;
    }

    if (typeof targetLi.scrollIntoView === "function") {
      targetLi.scrollIntoView({ behavior: getScrollBehavior(), block: "start" });
    }
    updateBossDialogueJumpLatest();
    if (typeof targetLi.querySelector === "function") {
      const targetBody = targetLi.querySelector(".boss-dialogue-msg-body");
      if (targetBody && targetBody.classList) {
        targetBody.classList.remove("md-clamped-msg");
      }
      const targetToggle = targetLi.querySelector(".btn-text-toggle");
      if (targetToggle) {
        targetToggle.textContent = "Show less";
        if (typeof targetToggle.setAttribute === "function") {
          targetToggle.setAttribute("aria-expanded", "true");
        }
      }
    }
    targetLi.classList.add("is-spotlight-target");
    state.bossSpotlightHighlightKey = targetKey;
    state.bossSpotlightHighlightTicketId = activeDetail.id;
    state.bossSpotlightHighlightTimerId = setTimeout(() => {
      clearBossSpotlightHighlight();
    }, BOSS_SPOTLIGHT_HIGHLIGHT_MS);
  }

  function clearFallbackFrictionToggles() {
    if (!els.bossCrewFriction || !els.bossCrewFriction.children) {
      return;
    }
    const children = Array.from(els.bossCrewFriction.children);
    for (const child of children) {
      if (
        child &&
        child.tagName === "BUTTON" &&
        child.classList &&
        (child.classList.contains("btn-text-toggle") ||
          child.classList.contains("crew-friction-jump-btn"))
      ) {
        els.bossCrewFriction.removeChild(child);
      }
    }
  }

