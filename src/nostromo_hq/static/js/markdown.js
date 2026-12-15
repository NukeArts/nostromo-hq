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

  function buildExternalMarkdownAnchor(href, content) {
    const linkEl = el("a", "md-link");
    linkEl.href = href;
    linkEl.target = "_blank";
    linkEl.rel = "noopener noreferrer";
    if (typeof content === "string") {
      linkEl.textContent = content;
    } else if (content) {
      linkEl.appendChild(content);
    }
    return linkEl;
  }

  function consumeInlineCodeSpan(text, startIndex, runsByLen) {
    let runEnd = startIndex + 1;
    while (runEnd < text.length && text[runEnd] === "`") {
      runEnd += 1;
    }
    const tickLen = runEnd - startIndex;
    const closePos = findNextBacktickRun(runsByLen, tickLen, runEnd);
    if (closePos === -1) {
      return { plainText: text.slice(startIndex, runEnd), nextIndex: runEnd };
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
    return {
      node: el("code", "md-inline-code", codeText),
      nextIndex: closePos + tickLen,
    };
  }

  function consumeInlineMarkdownLink(text, startIndex, runsByLen, linkIndex, depth) {
    const parsedLink = parseMarkdownLinkAt(text, startIndex, runsByLen, linkIndex);
    if (!parsedLink) {
      return null;
    }
    const classified = classifyMarkdownLinkUrl(parsedLink.rawUrl);
    if (!classified) {
      return {
        plainText: text.slice(startIndex, parsedLink.endIndex),
        nextIndex: parsedLink.endIndex,
      };
    }
    if (classified.kind === "external") {
      const labelFrag = renderInlineMarkdown(parsedLink.label, depth + 1, { insideLink: true });
      return {
        node: buildExternalMarkdownAnchor(classified.href, labelFrag),
        nextIndex: parsedLink.endIndex,
      };
    }
    if (classified.kind === "file") {
      const chipEl = el("code", "md-inline-code md-file-link");
      setCustomTooltip(chipEl, classified.fullPath);
      chipEl.textContent = formatFileLinkLabel(parsedLink.label);
      return { node: chipEl, nextIndex: parsedLink.endIndex };
    }
    return { node: null, nextIndex: parsedLink.endIndex };
  }

  function consumeInlineEmphasis(text, startIndex, runsByLen, depth, options, emphasisState) {
    let runEnd = startIndex + 1;
    while (runEnd < text.length && text[runEnd] === "*") {
      runEnd += 1;
    }
    const runLen = runEnd - startIndex;
    if (runLen >= 4) {
      return { plainText: text.slice(startIndex, runEnd), nextIndex: runEnd };
    }

    if (runLen >= 2 && !emphasisState.boldUnavailable) {
      const afterOpen = startIndex + 2;
      const nextChar = afterOpen < text.length ? text[afterOpen] : "";
      const canOpenBold =
        runLen === 2
          ? Boolean(nextChar) && !/\s/.test(nextChar)
          : afterOpen + 1 < text.length && !/\s/.test(text[afterOpen + 1]);
      if (canOpenBold) {
        const closePos = findClosingBold(text, afterOpen, runsByLen);
        if (closePos !== -1 && closePos > afterOpen) {
          const strong = el("strong");
          strong.appendChild(
            renderInlineMarkdown(text.slice(afterOpen, closePos), depth + 1, options)
          );
          return { node: strong, nextIndex: closePos + 2 };
        }
        emphasisState.boldUnavailable = true;
      }
    }

    if (runLen === 1 && !emphasisState.italicUnavailable) {
      const afterOpen = startIndex + 1;
      const nextChar = afterOpen < text.length ? text[afterOpen] : "";
      const canOpenItalic =
        Boolean(nextChar) && !/\s/.test(nextChar) && !MD_CLOSING_PUNCT_RE.test(nextChar);
      if (canOpenItalic) {
        const closePos = findClosingItalic(text, afterOpen, runsByLen);
        if (closePos !== -1 && closePos > afterOpen) {
          const em = el("em");
          em.appendChild(renderInlineMarkdown(text.slice(afterOpen, closePos), depth + 1, options));
          return { node: em, nextIndex: closePos + 1 };
        }
        emphasisState.italicUnavailable = true;
      }
    }

    return { plainText: text.slice(startIndex, runEnd), nextIndex: runEnd };
  }

  function consumeBareUrl(text, startIndex, runsByLen) {
    if (startIndex > 0) {
      const prev = text[startIndex - 1];
      if (!/[\s(\[<:\-]/.test(prev)) {
        return null;
      }
      if (prev === "(" && startIndex >= 2 && text[startIndex - 2] === "]") {
        return null;
      }
      if (
        prev === ":" &&
        /\b(?:blob|view-source|java[s]cript|data|vbscript|about|file|ftp|ws|wss|chrome|mailto|tel):$/i.test(
          text.slice(Math.max(0, startIndex - 24), startIndex)
        )
      ) {
        return null;
      }
    }
    const schemeMatch = /^https?:\/\//i.exec(text.slice(startIndex, startIndex + 8));
    if (!schemeMatch) {
      return null;
    }

    const schemeLen = schemeMatch[0].length;
    let end = startIndex + schemeLen;
    let parenDepth = 0;
    let bracketDepth = 0;

    while (end < text.length) {
      const ch = text[end];
      if (/[\s<>\x22\x27\x60\u0000-\u001F\u007F]/.test(ch)) {
        break;
      }
      if (ch === "(") {
        parenDepth += 1;
      } else if (ch === ")") {
        if (parenDepth === 0) {
          break;
        }
        parenDepth -= 1;
      } else if (ch === "[") {
        bracketDepth += 1;
      } else if (ch === "]") {
        if (bracketDepth === 0) {
          break;
        }
        bracketDepth -= 1;
      } else if (ch === "*") {
        const isBold =
          end + 1 < text.length &&
          text[end + 1] === "*" &&
          end + 2 < text.length &&
          !/\s/.test(text[end + 2]) &&
          findClosingBold(text, end + 2, runsByLen) !== -1;
        const isItalic =
          !isBold &&
          end + 1 < text.length &&
          text[end + 1] !== "*" &&
          !/\s/.test(text[end + 1]) &&
          !MD_CLOSING_PUNCT_RE.test(text[end + 1]) &&
          findClosingItalic(text, end + 1, runsByLen) !== -1;
        if (isBold || isItalic) {
          break;
        }
      }
      end += 1;
    }

    let candidate = text.slice(startIndex, end);
    while (candidate.length > schemeLen) {
      const last = candidate[candidate.length - 1];
      if (
        last === "." ||
        last === "," ||
        last === ";" ||
        last === "!" ||
        last === "?" ||
        last === ":"
      ) {
        candidate = candidate.slice(0, -1);
        continue;
      }
      break;
    }

    if (candidate.length <= schemeLen || /^https?:\/\/[.]+(?:[/:?#]|$)/i.test(candidate)) {
      return null;
    }

    const classified = classifyMarkdownLinkUrl(candidate);
    if (!classified || classified.kind !== "external") {
      return null;
    }

    return {
      node: buildExternalMarkdownAnchor(classified.href, candidate),
      nextIndex: startIndex + candidate.length,
    };
  }

  function renderInlineMarkdown(text, depth = 0, options = {}) {
    const fragment = document.createDocumentFragment();
    if (!text) return fragment;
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
    const emphasisState = { boldUnavailable: false, italicUnavailable: false };
    let plainBuf = "";
    let i = 0;

    const flushPlain = () => {
      if (!plainBuf) return;
      fragment.appendChild(document.createTextNode(plainBuf));
      plainBuf = "";
    };

    while (i < text.length) {
      const ch = text[i];
      let consumed = null;
      if (ch === "`") {
        consumed = consumeInlineCodeSpan(text, i, runsByLen);
      } else if (ch === "[" && !insideLink && linkIndex !== null) {
        consumed = consumeInlineMarkdownLink(text, i, runsByLen, linkIndex, depth);
      } else if ((ch === "h" || ch === "H") && !insideLink) {
        consumed = consumeBareUrl(text, i, runsByLen);
      } else if (ch === "*") {
        consumed = consumeInlineEmphasis(text, i, runsByLen, depth, options, emphasisState);
      }

      if (!consumed) {
        plainBuf += ch;
        i += 1;
        continue;
      }
      if (consumed.plainText !== undefined) {
        plainBuf += consumed.plainText;
      } else {
        flushPlain();
        if (consumed.node) fragment.appendChild(consumed.node);
      }
      i = consumed.nextIndex;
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

  function artifactFullTextKey(artifact) {
    if (!artifact) return "";
    return `${artifact.relative_path || ""}|${artifact.project || ""}`;
  }

  function createArtifactPreviewElement(artifact, mode) {
    const normalizedMode = mode === "raw" ? "raw" : "rendered";
    const normalizedText = normalizeMarkdownInput(artifact ? artifact.preview : "");
    const projectName = artifact && artifact.project ? String(artifact.project) : "";
    const excerpt = buildTextExcerpt(normalizedText, REPORT_EXCERPT_MAX_LINES, false, REPORT_EXCERPT_MAX_CHARS);
    registerReportFullText(artifactFullTextKey(artifact), normalizedText);
    if (normalizedMode === "raw") {
      const pre = el(
        "pre",
        `artifact-preview artifact-preview-raw mono${excerpt.truncated ? " is-excerpt-truncated" : ""}`,
        excerpt.text.trim() ? excerpt.text : "(Empty file)"
      );
      if (excerpt.truncated) pre.setAttribute("data-excerpt-note", excerptNote(excerpt));
      pre.setAttribute("data-preview-mode", "raw");
      pre.setAttribute("data-artifact-project", projectName);
      return pre;
    }
    const rendered = el(
      "div",
      `artifact-preview artifact-preview-rendered md-preview${excerpt.truncated ? " is-excerpt-truncated" : ""}`
    );
    if (excerpt.truncated) rendered.setAttribute("data-excerpt-note", excerptNote(excerpt));
    rendered.setAttribute("data-preview-mode", "rendered");
    rendered.setAttribute("data-artifact-project", projectName);
    rendered.appendChild(renderMarkdownToFragment(excerpt.text));
    return rendered;
  }
