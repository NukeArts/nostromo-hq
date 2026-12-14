  function parseMarkdownLinkAt(text, startIndex, runsByLen, linkIndex = null) {
    if (
      typeof text !== "string" ||
      startIndex < 0 ||
      startIndex >= text.length ||
      text[startIndex] !== "["
    ) {
      return null;
    }
    if (startIndex > 0 && text[startIndex - 1] === "!") {
      return null;
    }

    let closeBracket = -1;
    if (linkIndex) {
      const matched = linkIndex.bracketMatches.get(startIndex);
      if (matched === undefined) {
        return null;
      }
      closeBracket = matched;
    } else {
      let bracketDepth = 1;
      let pos = startIndex + 1;
      while (pos < text.length) {
        const ch = text[pos];
        if (ch === "\n") {
          return null;
        }
        if (ch === "`") {
          let end = pos + 1;
          while (end < text.length && text[end] === "`") {
            end += 1;
          }
          const tickLen = end - pos;
          const closeTick = findNextBacktickRun(runsByLen, tickLen, end);
          if (closeTick !== -1) {
            pos = closeTick + tickLen;
            continue;
          }
          pos = end;
          continue;
        }
        if (ch === "[") {
          bracketDepth += 1;
        } else if (ch === "]") {
          bracketDepth -= 1;
          if (bracketDepth === 0) {
            closeBracket = pos;
            break;
          }
        }
        pos += 1;
      }
      if (closeBracket === -1) {
        return null;
      }
    }

    const label = text.slice(startIndex + 1, closeBracket);
    if (!label.trim()) {
      return null;
    }

    const urlOpen = closeBracket + 1;
    if (urlOpen >= text.length || text[urlOpen] !== "(") {
      return null;
    }

    let closeParen = -1;
    if (linkIndex) {
      const matched = linkIndex.parenMatches.get(urlOpen);
      if (matched === undefined) {
        return null;
      }
      closeParen = matched;
    } else {
      let parenDepth = 1;
      let pos = urlOpen + 1;
      while (pos < text.length) {
        const ch = text[pos];
        if (ch === "\n") {
          return null;
        }
        if (ch === "(") {
          parenDepth += 1;
        } else if (ch === ")") {
          parenDepth -= 1;
          if (parenDepth === 0) {
            closeParen = pos;
            break;
          }
        }
        pos += 1;
      }
      if (closeParen === -1) {
        return null;
      }
    }

    const rawUrl = text.slice(urlOpen + 1, closeParen);
    return {
      label,
      rawUrl,
      endIndex: closeParen + 1,
    };
  }

  function renderInlineMarkdown(text, depth = 0, options = {}) {
    const fragment = document.createDocumentFragment();
    if (!text) {
      return fragment;
    }
    if (depth >= MAX_MD_INLINE_DEPTH) {
      fragment.appendChild(document.createTextNode(text));
      return fragment;
    }

    const insideLink = Boolean(options && options.insideLink);
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    const linkIndex =
      !insideLink && text.includes("](") && text.includes(")")
        ? indexMarkdownLinkDelimiters(text, runsByLen)
        : null;
    let boldUnavailable = false;
    let italicUnavailable = false;
    let plainBuf = "";
    let i = 0;

    const flushPlain = () => {
      if (plainBuf) {
        fragment.appendChild(document.createTextNode(plainBuf));
        plainBuf = "";
      }
    };

    while (i < text.length) {
      const ch = text[i];

      if (ch === "`") {
        let runEnd = i + 1;
        while (runEnd < text.length && text[runEnd] === "`") {
          runEnd += 1;
        }
        const tickLen = runEnd - i;
        const closePos = findNextBacktickRun(runsByLen, tickLen, runEnd);
        if (closePos !== -1) {
          let codeText = text.slice(runEnd, closePos);
          if (
            codeText.length >= 2 &&
            codeText.startsWith(" ") &&
            codeText.endsWith(" ") &&
            codeText.trim().length > 0
          ) {
            codeText = codeText.slice(1, -1);
          }
          flushPlain();
          fragment.appendChild(el("code", "md-inline-code", codeText));
          i = closePos + tickLen;
          continue;
        }
        plainBuf += text.slice(i, runEnd);
        i = runEnd;
        continue;
      }

      if (ch === "[" && !insideLink && linkIndex !== null) {
        const parsedLink = parseMarkdownLinkAt(text, i, runsByLen, linkIndex);
        if (parsedLink) {
          const classified = classifyMarkdownLinkUrl(parsedLink.rawUrl);
          if (classified) {
            flushPlain();
            if (classified.kind === "external") {
              const linkEl = el("a", "md-link");
              linkEl.href = classified.href;
              linkEl.target = "_blank";
              linkEl.rel = "noopener noreferrer";
              linkEl.appendChild(
                renderInlineMarkdown(parsedLink.label, depth + 1, { insideLink: true })
              );
              fragment.appendChild(linkEl);
            } else if (classified.kind === "file") {
              const chipEl = el("code", "md-inline-code md-file-link");
              setCustomTooltip(chipEl, classified.fullPath);
              chipEl.textContent = formatFileLinkLabel(parsedLink.label);
              fragment.appendChild(chipEl);
            }
            i = parsedLink.endIndex;
            continue;
          }
        }
      }

      if (ch === "*") {
        let runEnd = i + 1;
        while (runEnd < text.length && text[runEnd] === "*") {
          runEnd += 1;
        }
        const runLen = runEnd - i;

        if (runLen >= 4) {
          plainBuf += text.slice(i, runEnd);
          i = runEnd;
          continue;
        }

        if (runLen >= 2 && !boldUnavailable) {
          const afterOpen = i + 2;
          const nextChar = afterOpen < text.length ? text[afterOpen] : "";
          const canOpenBold =
            runLen === 2
              ? Boolean(nextChar) && !/\s/.test(nextChar)
              : afterOpen + 1 < text.length && !/\s/.test(text[afterOpen + 1]);
          if (canOpenBold) {
            const closePos = findClosingBold(text, afterOpen, runsByLen);
            if (closePos !== -1 && closePos > afterOpen) {
              flushPlain();
              const strong = el("strong");
              strong.appendChild(
                renderInlineMarkdown(text.slice(afterOpen, closePos), depth + 1, options)
              );
              fragment.appendChild(strong);
              i = closePos + 2;
              continue;
            }
            boldUnavailable = true;
          }
        }

        if (runLen === 1 && !italicUnavailable) {
          const afterOpen = i + 1;
          const nextChar = afterOpen < text.length ? text[afterOpen] : "";
          const canOpenItalic =
            Boolean(nextChar) && !/\s/.test(nextChar) && !MD_CLOSING_PUNCT_RE.test(nextChar);
          if (canOpenItalic) {
            const closePos = findClosingItalic(text, afterOpen, runsByLen);
            if (closePos !== -1 && closePos > afterOpen) {
              flushPlain();
              const em = el("em");
              em.appendChild(
                renderInlineMarkdown(text.slice(afterOpen, closePos), depth + 1, options)
              );
              fragment.appendChild(em);
              i = closePos + 1;
              continue;
            }
            italicUnavailable = true;
          }
        }

        plainBuf += text.slice(i, runEnd);
        i = runEnd;
        continue;
      }

      plainBuf += ch;
      i += 1;
    }

    flushPlain();
    return fragment;
  }

  function buildMarkdownTable(lines, startIndex) {
    const headerCells = splitMarkdownTableRow(lines[startIndex]);
    const alignments = parseMarkdownTableAlignments(lines[startIndex + 1]) || [];
    const bodyRows = [];

    let idx = startIndex + 2;
    while (idx < lines.length) {
      const line = lines[idx];
      if (
        !line.trim() ||
        !line.includes("|") ||
        MD_FENCE_OPEN_RE.test(line) ||
        MD_HEADING_RE.test(line) ||
        MD_HR_RE.test(line) ||
        MD_BLOCKQUOTE_RE.test(line) ||
        parseMarkdownListItem(line) !== null
      ) {
        break;
      }
      bodyRows.push(splitMarkdownTableRow(line));
      idx += 1;
    }

    let colCount = Math.max(headerCells.length, alignments.length);
    for (const row of bodyRows) {
      if (row.length > colCount) {
        colCount = row.length;
      }
    }

    const wrap = el("div", "md-table-wrap");
    const table = el("table", "md-table");

    const thead = el("thead");
    const headRow = el("tr");
    for (let c = 0; c < colCount; c += 1) {
      const align = alignments[c] || null;
      const th = el("th", align ? `md-align-${align}` : "");
      th.scope = "col";
      if (align) {
        th.style.textAlign = align;
      }
      th.appendChild(renderInlineMarkdown(c < headerCells.length ? headerCells[c] : ""));
      headRow.appendChild(th);
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el("tbody");
    for (const row of bodyRows) {
      const tr = el("tr");
      for (let c = 0; c < colCount; c += 1) {
        const align = alignments[c] || null;
        const td = el("td", align ? `md-align-${align}` : "");
        if (align) {
          td.style.textAlign = align;
        }
        td.appendChild(renderInlineMarkdown(c < row.length ? row[c] : ""));
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    wrap.appendChild(table);

    return { element: wrap, nextIndex: idx };
  }

  function buildMarkdownList(lines, startIndex, baseIndent, depth) {
    const firstItem = parseMarkdownListItem(lines[startIndex]);
    const listType = firstItem.type;
    const listEl = el(listType, listType === "ul" ? "md-list md-ul" : "md-list md-ol");
    if (listType === "ol" && firstItem.start !== 1) {
      listEl.start = firstItem.start;
    }

    let idx = startIndex;
    let lastLi = null;
    let lastLabelTarget = null;

    while (idx < lines.length) {
      if (!lines[idx].trim()) {
        let lookahead = idx + 1;
        while (lookahead < lines.length && !lines[lookahead].trim()) {
          lookahead += 1;
        }
        if (lookahead >= lines.length) {
          idx = lookahead;
          break;
        }
        const nextItem = parseMarkdownListItem(lines[lookahead]);
        if (
          nextItem &&
          (nextItem.indent > baseIndent ||
            (nextItem.indent === baseIndent && nextItem.type === listType))
        ) {
          idx = lookahead;
          continue;
        }
        break;
      }

      const item = parseMarkdownListItem(lines[idx]);
      if (!item) {
        break;
      }
      if (item.indent < baseIndent) {
        break;
      }
      if (item.indent > baseIndent) {
        if (lastLi && depth < MAX_MD_BLOCK_DEPTH) {
          const nested = buildMarkdownList(lines, idx, item.indent, depth + 1);
          lastLi.appendChild(nested.element);
          idx = nested.nextIndex;
          continue;
        }
        break;
      }
      if (item.type !== listType) {
        break;
      }

      const li = el("li");
      let labelTarget = li;
      if (listType === "ul") {
        const taskMatch = MD_TASK_ITEM_RE.exec(item.content);
        if (taskMatch) {
          const isChecked = taskMatch[1].toLowerCase() === "x";
          li.className = "md-task-item";
          const checkbox = document.createElement("input");
          checkbox.type = "checkbox";
          checkbox.className = "md-task-checkbox";
          checkbox.disabled = true;
          checkbox.checked = isChecked;
          checkbox.tabIndex = -1;
          checkbox.setAttribute("aria-label", isChecked ? "Completed task" : "Incomplete task");
          li.appendChild(checkbox);

          const labelSpan = el("span", "md-task-label");
          labelSpan.appendChild(renderInlineMarkdown(taskMatch[2] || ""));
          li.appendChild(labelSpan);
          labelTarget = labelSpan;
        } else {
          li.appendChild(renderInlineMarkdown(item.content));
        }
      } else {
        li.appendChild(renderInlineMarkdown(item.content));
      }

      listEl.appendChild(li);
      lastLi = li;
      lastLabelTarget = labelTarget;
      idx += 1;

      while (idx < lines.length) {
        const contLine = lines[idx];
        if (!contLine.trim()) {
          break;
        }
        if (
          parseMarkdownListItem(contLine) !== null ||
          MD_FENCE_OPEN_RE.test(contLine) ||
          MD_HEADING_RE.test(contLine) ||
          MD_HR_RE.test(contLine) ||
          MD_BLOCKQUOTE_RE.test(contLine) ||
          isMarkdownTableStart(lines, idx)
        ) {
          break;
        }
        const leadingMatch = /^([ \t]*)/.exec(contLine);
        const contIndent = leadingMatch ? measureMarkdownIndent(leadingMatch[1]) : 0;
        if (contIndent > baseIndent) {
          lastLabelTarget.appendChild(document.createTextNode(" "));
          lastLabelTarget.appendChild(renderInlineMarkdown(contLine.trim()));
          idx += 1;
        } else {
          break;
        }
      }
    }

    return { element: listEl, nextIndex: idx };
  }

  function parseMarkdownBlocks(lines, depth = 0) {
    const fragment = document.createDocumentFragment();
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];

      if (!line.trim()) {
        i += 1;
        continue;
      }

      const fenceMatch = MD_FENCE_OPEN_RE.exec(line);
      if (fenceMatch) {
        const fenceLen = fenceMatch[1].length;
        const langToken = fenceMatch[2].trim().split(/\s+/)[0] || "";
        const codeLines = [];
        i += 1;
        while (i < lines.length) {
          const closeMatch = MD_FENCE_CLOSE_RE.exec(lines[i]);
          if (closeMatch && closeMatch[1].length >= fenceLen) {
            i += 1;
            break;
          }
          codeLines.push(lines[i]);
          i += 1;
        }
        const pre = el("pre", "md-code-block");
        const code = el("code");
        if (langToken) {
          pre.setAttribute("data-lang", langToken);
          code.setAttribute("data-lang", langToken);
        }
        code.textContent = codeLines.join("\n");
        pre.appendChild(code);
        fragment.appendChild(pre);
        continue;
      }

      const headingMatch = MD_HEADING_RE.exec(line);
      if (headingMatch) {
        const level = Math.min(6, Math.max(1, headingMatch[1].length));
        const rawHeading = (headingMatch[2] || "").replace(/\s+#+\s*$/, "").trim();
        const headingEl = el(`h${level}`, `md-h${level}`);
        headingEl.appendChild(renderInlineMarkdown(rawHeading));
        fragment.appendChild(headingEl);
        i += 1;
        continue;
      }

      if (MD_HR_RE.test(line)) {
        fragment.appendChild(el("hr", "md-hr"));
        i += 1;
        continue;
      }

      if (MD_BLOCKQUOTE_RE.test(line)) {
        const quoteLines = [];
        while (i < lines.length) {
          const quoteMatch = MD_BLOCKQUOTE_RE.exec(lines[i]);
          if (!quoteMatch) {
            break;
          }
          quoteLines.push(quoteMatch[1]);
          i += 1;
        }
        const blockquote = el("blockquote", "md-blockquote");
        if (depth < MAX_MD_BLOCK_DEPTH) {
          blockquote.appendChild(parseMarkdownBlocks(quoteLines, depth + 1));
        } else {
          const fallbackP = el("p");
          fallbackP.appendChild(renderInlineMarkdown(quoteLines.join(" ")));
          blockquote.appendChild(fallbackP);
        }
        fragment.appendChild(blockquote);
        continue;
      }

      if (isMarkdownTableStart(lines, i)) {
        const parsedTable = buildMarkdownTable(lines, i);
        fragment.appendChild(parsedTable.element);
        i = parsedTable.nextIndex;
        continue;
      }

      const listItem = parseMarkdownListItem(line);
      if (listItem) {
        const parsedList = buildMarkdownList(lines, i, listItem.indent, depth);
        fragment.appendChild(parsedList.element);
        i = parsedList.nextIndex;
        continue;
      }

      const paragraphLines = [line.trim()];
      i += 1;
      while (i < lines.length && !isMarkdownBlockBoundary(lines, i)) {
        paragraphLines.push(lines[i].trim());
        i += 1;
      }
      const p = el("p");
      p.appendChild(renderInlineMarkdown(paragraphLines.join(" ")));
      fragment.appendChild(p);
    }

    return fragment;
  }

  function renderMarkdownToFragment(markdownText, emptyFallback) {
    const normalized = normalizeMarkdownInput(markdownText);
    if (!normalized.trim()) {
      const emptyFrag = document.createDocumentFragment();
      const fallbackText = emptyFallback === undefined ? "(Empty file)" : String(emptyFallback);
      emptyFrag.appendChild(el("p", "md-empty", fallbackText));
      return emptyFrag;
    }
    const lines = normalized.split("\n");
    return parseMarkdownBlocks(lines, 0);
  }

  function createArtifactPreviewElement(artifact, mode) {
    const normalizedMode = mode === "raw" ? "raw" : "rendered";
    const normalizedText = normalizeMarkdownInput(artifact ? artifact.preview : "");
    const projectName = artifact && artifact.project ? String(artifact.project) : "";
    if (normalizedMode === "raw") {
      const pre = el(
        "pre",
        "artifact-preview artifact-preview-raw mono",
        normalizedText.trim() ? normalizedText : "(Empty file)"
      );
      pre.setAttribute("data-preview-mode", "raw");
      pre.setAttribute("data-artifact-project", projectName);
      return pre;
    }
    const rendered = el("div", "artifact-preview artifact-preview-rendered md-preview");
    rendered.setAttribute("data-preview-mode", "rendered");
    rendered.setAttribute("data-artifact-project", projectName);
    rendered.appendChild(renderMarkdownToFragment(normalizedText));
    return rendered;
  }

  function nonEmptyString(value) {
    return typeof value === "string" ? value.trim() : "";
  }

  function formatElapsedFromIso(isoString, nowMs = Date.now()) {
    const startedMs = parseStrictIsoTimestampMs(isoString);
    if (startedMs === null || !Number.isFinite(nowMs)) {
      return "—";
    }
    const elapsedSeconds = Math.max(0, Math.floor((nowMs - startedMs) / 1000));
    return formatDuration(elapsedSeconds);
  }

  function resolvePositiveInt(value) {
    return typeof value === "number" && Number.isInteger(value) && value >= 1 ? value : null;
  }

  function findCrewRunInStateForActiveCrew(crew) {
    const runs =
      state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
    const targetKey =
      typeof normalizeTicketKey === "function"
        ? normalizeTicketKey(crew && crew.ticket_key)
        : nonEmptyString(crew && crew.ticket_key).toUpperCase();
    if (!targetKey) {
      return null;
    }
    const keyOf = (item) =>
      typeof normalizeTicketKey === "function"
        ? normalizeTicketKey(item && item.ticket_key)
        : nonEmptyString(item && item.ticket_key).toUpperCase();
    return (
      runs.find((run) => run && run.status === "running" && keyOf(run) === targetKey) ||
      runs.find((run) => run && keyOf(run) === targetKey) ||
      null
    );
  }

  function resolveAgentRunningStartedAt(crew, matchedRun) {
    const candidates = [
      crew && crew.started_at,
      crew && crew.stage_started_at,
      matchedRun && matchedRun.started_at,
      matchedRun && matchedRun.stage_started_at,
    ];
    for (const candidate of candidates) {
      if (typeof candidate === "string" && parseStrictIsoTimestampMs(candidate) !== null) {
        return candidate.trim();
      }
    }
    return null;
  }

  function formatAgentRunningStageLabel(role, crew) {
    const normalizedRole = String(role || "").trim().toLowerCase();
    const rawStage =
      crew && typeof crew.stage === "string" ? crew.stage.trim().toUpperCase() : "";
    const cycle = resolvePositiveInt(crew && crew.cycle);
    const maxCycles = resolvePositiveInt(crew && crew.max_cycles);
    const cycleSuffix =
      cycle !== null ? (maxCycles !== null ? ` · C${cycle}/${maxCycles}` : ` · C${cycle}`) : "";

    if (normalizedRole === "boss") {
      if (rawStage === "RESEARCH") {
        return "Boss · Research";
      }
      if (rawStage === "BOSS-PLAN") {
        return "Boss · Plan";
      }
      if (rawStage === "BOSS-SHIP") {
        return "Boss · Ship";
      }
      return "Boss";
    }
    if (normalizedRole === "ui-designer") {
      return "UI-Designer";
    }
    if (normalizedRole === "dev") {
      return `Dev${cycleSuffix}`;
    }
    if (normalizedRole === "qa") {
      return `QA${cycleSuffix}`;
    }
    if (normalizedRole === "ui-grader") {
      return `UI-Grader${cycleSuffix}`;
    }
    return "Active";
  }

  function getMountedAgentElapsedNodes() {
    const found = [];
    const seen = new Set();
    const collectFromRoot = (root) => {
      if (!root || typeof root.querySelectorAll !== "function") {
        return;
      }
      const nodes = root.querySelectorAll(".agent-running-elapsed");
      if (!nodes) {
        return;
      }
      for (const node of Array.from(nodes)) {
        if (!node || seen.has(node) || typeof node.getAttribute !== "function") {
          continue;
        }
        const iso = node.getAttribute("data-started-at");
        if (parseStrictIsoTimestampMs(iso) !== null) {
          seen.add(node);
          found.push(node);
        }
      }
    };
    if (els.agentContainers) {
      for (const container of Object.values(els.agentContainers)) {
        collectFromRoot(container);
      }
    }
    if (found.length === 0 && typeof document.querySelectorAll === "function") {
      collectFromRoot(document);
    }
    return found;
  }

  function stopAgentElapsedTicker() {
    if (state.agentElapsedTimerId !== null) {
      if (typeof window.clearInterval === "function") {
        window.clearInterval(state.agentElapsedTimerId);
      }
      state.agentElapsedTimerId = null;
    }
  }

  function tickAgentRunningElapsed() {
    const nodes = getMountedAgentElapsedNodes();
    if (nodes.length === 0) {
      stopAgentElapsedTicker();
      return;
    }
    const nowMs = Date.now();
    for (const node of nodes) {
      const iso = node.getAttribute("data-started-at");
      const nextText = formatElapsedFromIso(iso, nowMs);
      if (node.textContent !== nextText) {
        node.textContent = nextText;
      }
    }
  }

  function syncAgentElapsedTicker() {
    const nodes = getMountedAgentElapsedNodes();
    if (nodes.length === 0) {
      stopAgentElapsedTicker();
      return;
    }
    tickAgentRunningElapsed();
    if (state.agentElapsedTimerId === null && typeof window.setInterval === "function") {
      state.agentElapsedTimerId = window.setInterval(tickAgentRunningElapsed, 1000);
    }
  }

