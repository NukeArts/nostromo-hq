  function splitBalancedCommaClauses(text) {
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    const rawClauses = [];
    let parenDepth = 0;
    let bracketDepth = 0;
    let start = 0;

    for (let i = 0; i < text.length; i += 1) {
      const ch = text[i];
      if (ch === "`") {
        i = advanceBalancedBacktick(text, i, runsByLen);
        continue;
      }
      if (ch === "(") {
        parenDepth += 1;
      } else if (ch === ")") {
        parenDepth = Math.max(0, parenDepth - 1);
      } else if (ch === "[") {
        bracketDepth += 1;
      } else if (ch === "]") {
        bracketDepth = Math.max(0, bracketDepth - 1);
      } else if (
        ch === "," &&
        parenDepth === 0 &&
        bracketDepth === 0 &&
        i + 1 < text.length &&
        (text[i + 1] === " " || text[i + 1] === "\t")
      ) {
        const cleaned = cleanLegacyClause(text.slice(start, i));
        if (cleaned) {
          rawClauses.push(cleaned);
        }
        start = i + 1;
      }
    }
    if (start < text.length) {
      const cleaned = cleanLegacyClause(text.slice(start));
      if (cleaned) {
        rawClauses.push(cleaned);
      }
    }
    if (rawClauses.length < 2) {
      return rawClauses;
    }
    const normalized = [];
    for (let i = 0; i < rawClauses.length; i += 1) {
      let item = rawClauses[i];
      if (i > 0) {
        const stripped = item.replace(/^and\s+(?=[\p{L}\p{N}`])/iu, "").trim();
        if (stripped && /[\p{L}\p{N}]/u.test(stripped)) {
          item = stripped;
        }
      }
      const cleaned = cleanLegacyClause(item);
      if (cleaned) {
        normalized.push(cleaned);
      }
    }
    return normalized;
  }

  function splitBalancedSentences(text) {
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    const sentences = [];
    let parenDepth = 0;
    let bracketDepth = 0;
    let start = 0;

    for (let i = 0; i < text.length; i += 1) {
      const ch = text[i];
      if (ch === "`") {
        i = advanceBalancedBacktick(text, i, runsByLen);
        continue;
      }
      if (ch === "(") {
        parenDepth += 1;
        continue;
      }
      if (ch === ")") {
        parenDepth = Math.max(0, parenDepth - 1);
        continue;
      }
      if (ch === "[") {
        bracketDepth += 1;
        continue;
      }
      if (ch === "]") {
        bracketDepth = Math.max(0, bracketDepth - 1);
        continue;
      }
      if (parenDepth !== 0 || bracketDepth !== 0) {
        continue;
      }
      if (ch !== "." && ch !== "!" && ch !== "?") {
        continue;
      }
      const next = i + 1 < text.length ? text[i + 1] : "";
      if (next !== " " && next !== "\t") {
        continue;
      }
      if (ch === ".") {
        const prev = i > 0 ? text[i - 1] : "";
        if (prev === ".") {
          continue;
        }
        const prefix = text.slice(start, i);
        if (LEGACY_SENTENCE_ABBREV_RE.test(prefix) || /(?:^|\s)\d+$/.test(prefix)) {
          continue;
        }
      }
      let nextWordIdx = i + 1;
      while (nextWordIdx < text.length && (text[nextWordIdx] === " " || text[nextWordIdx] === "\t")) {
        nextWordIdx += 1;
      }
      if (nextWordIdx >= text.length) {
        continue;
      }
      const nextChar = text[nextWordIdx];
      if (!/[\p{Lu}`]/u.test(nextChar)) {
        continue;
      }
      const cleaned = cleanLegacyClause(text.slice(start, i + 1));
      if (cleaned) {
        sentences.push(cleaned);
      }
      start = nextWordIdx;
      i = nextWordIdx - 1;
    }

    if (start < text.length) {
      const cleaned = cleanLegacyClause(text.slice(start));
      if (cleaned) {
        sentences.push(cleaned);
      }
    }
    return sentences;
  }

  function expandLegacyClauseChunk(chunk) {
    const semiClauses = splitBalancedSemicolons(chunk);
    if (semiClauses.length >= 2) {
      const firstColonIdx = findTopLevelClauseColon(semiClauses[0]);
      if (firstColonIdx !== -1) {
        const intro = cleanLegacyClause(semiClauses[0].slice(0, firstColonIdx));
        const firstItem = cleanLegacyClause(semiClauses[0].slice(firstColonIdx + 1));
        if (intro && firstItem) {
          return { intro, items: [firstItem, ...semiClauses.slice(1)] };
        }
      }
      return { intro: "", items: semiClauses };
    }

    const colonIdx = findTopLevelClauseColon(chunk);
    if (colonIdx !== -1) {
      const intro = cleanLegacyClause(chunk.slice(0, colonIdx));
      const rest = chunk.slice(colonIdx + 1).trim();
      if (intro && rest) {
        let items = splitBalancedSemicolons(rest);
        if (items.length < 2) {
          items = splitBalancedCommaClauses(rest);
        }
        if (items.length >= 2) {
          return { intro, items };
        }
      }
    }

    return null;
  }

  function parseLegacyDialogueBrick(normalizedText) {
    const collapsed = normalizedText.replace(/\s*\n\s*/g, " ").trim();
    if (!collapsed) {
      return null;
    }
    const sentences = splitBalancedSentences(collapsed);

    if (sentences.length <= 1) {
      const only = sentences[0] || collapsed;
      const expanded = expandLegacyClauseChunk(only);
      if (expanded) {
        if (expanded.intro && expanded.items.length >= 1) {
          return { lead: `${expanded.intro}:`, bullets: expanded.items };
        }
        if (expanded.items.length >= 2) {
          return { lead: expanded.items[0], bullets: expanded.items.slice(1) };
        }
      }
      const commaFallback = splitBalancedCommaClauses(only);
      if (commaFallback.length >= 3) {
        return { lead: commaFallback[0], bullets: commaFallback.slice(1) };
      }
      return null;
    }

    let lead = "";
    const bullets = [];
    const firstExpanded = expandLegacyClauseChunk(sentences[0]);
    if (firstExpanded && firstExpanded.intro) {
      lead = `${firstExpanded.intro}:`;
      bullets.push(...firstExpanded.items);
    } else if (firstExpanded && firstExpanded.items.length >= 2) {
      lead = firstExpanded.items[0];
      bullets.push(...firstExpanded.items.slice(1));
    } else {
      lead = sentences[0];
    }

    for (let i = 1; i < sentences.length; i += 1) {
      const sentence = sentences[i];
      const expanded = expandLegacyClauseChunk(sentence);
      if (expanded) {
        if (expanded.intro) {
          bullets.push(expanded.intro);
        }
        bullets.push(...expanded.items);
      } else {
        bullets.push(sentence);
      }
    }

    const cleanBullets = bullets.map(cleanLegacyClause).filter(Boolean);
    if (!lead || cleanBullets.length === 0) {
      return null;
    }
    return { lead, bullets: cleanBullets };
  }

  function renderLegacyDialogueBrickToFragment(normalizedText) {
    if (!isLegacyDialogueBrick(normalizedText)) {
      return null;
    }
    const parsed = parseLegacyDialogueBrick(normalizedText);
    if (!parsed || !parsed.lead || parsed.bullets.length === 0) {
      return null;
    }
    const fragment = document.createDocumentFragment();
    const leadP = el("p");
    leadP.appendChild(renderInlineMarkdown(parsed.lead));
    fragment.appendChild(leadP);

    const listEl = el("ul", "md-list md-ul");
    for (const bullet of parsed.bullets) {
      const li = el("li");
      li.appendChild(renderInlineMarkdown(bullet));
      listEl.appendChild(li);
    }
    fragment.appendChild(listEl);
    return { fragment, bulletCount: parsed.bullets.length };
  }

  function classifyDialogueBareToken(tokenText, afterText) {
    if (!tokenText) {
      return "";
    }
    if (DIALOGUE_BRANCH_RE.test(tokenText)) {
      const slashIdx = tokenText.indexOf("/");
      return /[A-Za-z0-9]/.test(tokenText.slice(slashIdx + 1)) ? "md-inline-code" : "";
    }
    if (resolveBoardArtifactTarget(tokenText)) {
      return "note-token note-token-artifact";
    }
    if (DIALOGUE_PATH_RE.test(tokenText)) {
      const slashIdx = tokenText.indexOf("/");
      return /[A-Za-z0-9]/.test(tokenText.slice(slashIdx + 1)) ? "md-inline-code" : "";
    }
    if (DIALOGUE_CSS_VAR_RE.test(tokenText)) {
      return "md-inline-code";
    }
    if (RUN_NOTE_TICKET_RE.test(tokenText)) {
      return "note-token note-token-ticket";
    }
    if (RUN_NOTE_SHA_RE.test(tokenText)) {
      return "note-token note-token-sha";
    }
    const ratioMatch = DIALOGUE_RATIO_RE.exec(tokenText);
    if (ratioMatch) {
      if (DIALOGUE_RATIO_NON_PASS_AFTER_RE.test(afterText || "")) {
        return "note-token note-token-tests-partial";
      }
      const normPassed = ratioMatch[1].replace(/^0+/, "") || "0";
      const normTotal = ratioMatch[2].replace(/^0+/, "") || "0";
      return normTotal !== "0" && normPassed === normTotal
        ? "note-token note-token-tests"
        : "note-token note-token-tests-partial";
    }
    return "";
  }

  function buildDialogueHighlightedTextFragment(text, followingText = "", options = {}) {
    if (!text) {
      return null;
    }
    DIALOGUE_BARE_TOKEN_RE.lastIndex = 0;
    let match = DIALOGUE_BARE_TOKEN_RE.exec(text);
    if (match === null) {
      return null;
    }

    const fragment = document.createDocumentFragment();
    let lastIdx = 0;
    let hasHighlight = false;

    while (match !== null) {
      const startIdx = match.index;
      const rawMatch = match[0];
      const trailingMatch = DIALOGUE_TRAILING_PUNCT_RE.exec(rawMatch);
      const trailingPunct = trailingMatch ? trailingMatch[0] : "";
      const tokenText = trailingPunct
        ? rawMatch.slice(0, rawMatch.length - trailingPunct.length)
        : rawMatch;
      const afterText =
        trailingPunct + text.slice(startIdx + rawMatch.length) + String(followingText || "");
      const tokenClass = classifyDialogueBareToken(tokenText, afterText);

      if (tokenClass) {
        if (startIdx > lastIdx) {
          fragment.appendChild(document.createTextNode(text.slice(lastIdx, startIdx)));
        }
        if (tokenClass === "note-token note-token-ticket") {
          fragment.appendChild(createTicketJumpToken(tokenText));
        } else if (tokenClass === "note-token note-token-artifact") {
          fragment.appendChild(createArtifactJumpToken(tokenText, options));
        } else {
          fragment.appendChild(el("code", tokenClass, tokenText));
        }
        if (trailingPunct) {
          fragment.appendChild(document.createTextNode(trailingPunct));
        }
        hasHighlight = true;
        lastIdx = startIdx + rawMatch.length;
      }
      match = DIALOGUE_BARE_TOKEN_RE.exec(text);
    }

    if (!hasHighlight) {
      return null;
    }
    if (lastIdx < text.length) {
      fragment.appendChild(document.createTextNode(text.slice(lastIdx)));
    }
    return fragment;
  }

  function tryUpgradeInlineCodeJumpToken(codeEl, options = {}) {
    if (!codeEl || codeEl.nodeType !== 1) {
      return null;
    }
    const classList = codeEl.classList;
    const isInlineCode = classList
      ? classList.contains("md-inline-code") &&
      !classList.contains("md-file-link") &&
      !classList.contains("note-token")
      : /\bmd-inline-code\b/.test(String(codeEl.className || "")) &&
      !/\bmd-file-link\b/.test(String(codeEl.className || "")) &&
      !/\bnote-token\b/.test(String(codeEl.className || ""));
    if (!isInlineCode) {
      return null;
    }
    const trimmed = String(codeEl.textContent || "").trim();
    if (!trimmed) {
      return null;
    }
    if (RUN_NOTE_TICKET_RE.test(trimmed)) {
      return createTicketJumpToken(trimmed);
    }
    if (resolveBoardArtifactTarget(trimmed)) {
      return createArtifactJumpToken(trimmed, options);
    }
    return null;
  }

  function collectFollowingInlineText(childList, startIdx, baseTrailing) {
    let out = "";
    for (let j = startIdx + 1; j < childList.length; j += 1) {
      const sib = childList[j];
      if (!sib) {
        continue;
      }
      if (sib.nodeType === 3) {
        out += typeof sib.nodeValue === "string" ? sib.nodeValue : String(sib.textContent ?? "");
      } else if (sib.nodeType === 1) {
        const sibTag = String(sib.tagName || "").toUpperCase();
        if (DIALOGUE_TOKEN_BLOCK_TAGS.has(sibTag)) {
          return out;
        }
        out += String(sib.textContent ?? "");
      }
      if (out.length >= DIALOGUE_TRAILING_CONTEXT_MAX_CHARS) {
        return out.slice(0, DIALOGUE_TRAILING_CONTEXT_MAX_CHARS);
      }
    }
    if (baseTrailing && out.length < DIALOGUE_TRAILING_CONTEXT_MAX_CHARS) {
      out += baseTrailing;
    }
    return out.length > DIALOGUE_TRAILING_CONTEXT_MAX_CHARS
      ? out.slice(0, DIALOGUE_TRAILING_CONTEXT_MAX_CHARS)
      : out;
  }

  function highlightDialogueTechnicalTokensInElement(
    rootEl,
    inheritedTrailing = "",
    options = {}
  ) {
    if (!rootEl || rootEl.nodeType !== 1) {
      return;
    }
    const tagName = String(rootEl.tagName || "").toUpperCase();
    if (DIALOGUE_TOKEN_SKIP_TAGS.has(tagName)) {
      return;
    }
    const childList = rootEl.childNodes
      ? Array.from(rootEl.childNodes)
      : Array.isArray(rootEl.children)
        ? Array.from(rootEl.children)
        : [];
    if (childList.length === 0) {
      return;
    }

    const baseTrailing = DIALOGUE_TOKEN_BLOCK_TAGS.has(tagName) ? "" : String(inheritedTrailing || "");

    if (typeof rootEl.replaceChild === "function") {
      for (let idx = 0; idx < childList.length; idx += 1) {
        const child = childList[idx];
        if (!child) {
          continue;
        }
        const childTrailing = collectFollowingInlineText(childList, idx, baseTrailing);
        if (child.nodeType === 3) {
          const rawText =
            typeof child.nodeValue === "string"
              ? child.nodeValue
              : String(child.textContent ?? "");
          const frag = buildDialogueHighlightedTextFragment(rawText, childTrailing, options);
          if (frag) {
            rootEl.replaceChild(frag, child);
          }
        } else if (child.nodeType === 1) {
          const childTag = String(child.tagName || "").toUpperCase();
          if (childTag === "CODE") {
            const upgraded = tryUpgradeInlineCodeJumpToken(child, options);
            if (upgraded) {
              rootEl.replaceChild(upgraded, child);
            }
          } else if (!DIALOGUE_TOKEN_SKIP_TAGS.has(childTag)) {
            highlightDialogueTechnicalTokensInElement(child, childTrailing, options);
          }
        }
      }
      return;
    }

    let mutated = false;
    const nextNodes = [];
    for (let idx = 0; idx < childList.length; idx += 1) {
      const child = childList[idx];
      if (!child) {
        continue;
      }
      const childTrailing = collectFollowingInlineText(childList, idx, baseTrailing);
      if (child.nodeType === 3) {
        const rawText =
          typeof child.nodeValue === "string"
            ? child.nodeValue
            : String(child.textContent ?? "");
        const frag = buildDialogueHighlightedTextFragment(rawText, childTrailing, options);
        if (frag) {
          mutated = true;
          nextNodes.push(frag);
        } else {
          nextNodes.push(child);
        }
      } else if (child.nodeType === 1) {
        const childTag = String(child.tagName || "").toUpperCase();
        if (childTag === "CODE") {
          const upgraded = tryUpgradeInlineCodeJumpToken(child, options);
          if (upgraded) {
            mutated = true;
            nextNodes.push(upgraded);
          } else {
            nextNodes.push(child);
          }
        } else {
          if (!DIALOGUE_TOKEN_SKIP_TAGS.has(childTag)) {
            highlightDialogueTechnicalTokensInElement(child, childTrailing, options);
          }
          nextNodes.push(child);
        }
      } else {
        nextNodes.push(child);
      }
    }
    if (mutated) {
      clearNode(rootEl);
      for (const node of nextNodes) {
        rootEl.appendChild(node);
      }
    }
  }

  function createClampableMarkdown({
    text,
    fallback = "—",
    clampClass = "md-clamped-msg",
    maxLines = MSG_CLAMP_4_LINES,
    maxChars = MSG_CLAMP_4_CHARS,
    key = "",
    bodyClass = "boss-dialogue-msg-body",
    noteIdPrefix = "boss-msg",
    enhanceDialogue = true,
    allowClamp = true,
    project = "",
  }) {
    const normalized = normalizeClampText(text);
    const wrap = el("div", "clampable-block");
    const bodyEl = el("div", `${bodyClass} md-prose`);
    wrap.appendChild(bodyEl);

    if (!normalized) {
      bodyEl.appendChild(el("p", "md-empty", fallback));
      return wrap;
    }

    const legacyBrick = enhanceDialogue
      ? renderLegacyDialogueBrickToFragment(normalized)
      : null;
    if (legacyBrick) {
      bodyEl.appendChild(legacyBrick.fragment);
    } else {
      bodyEl.appendChild(renderMarkdownToFragment(normalized, fallback));
    }
    if (enhanceDialogue) {
      highlightDialogueTechnicalTokensInElement(bodyEl, "", { project });
    }
    const needsClamp =
      allowClamp &&
      (shouldClampMarkdown(normalized, maxChars, maxLines) ||
        Boolean(legacyBrick && legacyBrick.bulletCount >= 3));
    if (!needsClamp) {
      return wrap;
    }

    clampDomSeq += 1;
    const noteId = `${noteIdPrefix}-${shortHash(key || normalized)}-${clampDomSeq}`;
    bodyEl.id = noteId;

    const isExpanded = Boolean(key && state.expandedNotes.has(key));
    bodyEl.classList.toggle(clampClass, !isExpanded);

    const toggleBtn = el("button", "btn-text-toggle", isExpanded ? "Show less" : "Show more");
    toggleBtn.type = "button";
    toggleBtn.setAttribute("aria-expanded", String(isExpanded));
    toggleBtn.setAttribute("aria-controls", noteId);
    toggleBtn.addEventListener("click", () => {
      const currentlyExpanded = !bodyEl.classList.contains(clampClass);
      const nextExpanded = !currentlyExpanded;
      if (key) {
        setNoteExpanded(key, nextExpanded);
      }
      bodyEl.classList.toggle(clampClass, !nextExpanded);
      toggleBtn.textContent = nextExpanded ? "Show less" : "Show more";
      toggleBtn.setAttribute("aria-expanded", String(nextExpanded));
    });
    wrap.appendChild(toggleBtn);

    return wrap;
  }

  function summarizeBoardFiles(files) {
    let screenshotsCount = 0;
    let docsCount = 0;
    for (const filePath of files) {
      const lower = String(filePath || "").toLowerCase();
      if (
        lower.startsWith("screenshots/") ||
        lower.endsWith(".png") ||
        lower.endsWith(".jpg") ||
        lower.endsWith(".jpeg") ||
        lower.endsWith(".webp")
      ) {
        screenshotsCount += 1;
      } else {
        docsCount += 1;
      }
    }
    const parts = [];
    if (docsCount > 0) {
      parts.push(`${docsCount} doc${docsCount === 1 ? "" : "s"}`);
    }
    if (screenshotsCount > 0) {
      parts.push(`${screenshotsCount} screenshot${screenshotsCount === 1 ? "" : "s"}`);
    }
    return parts.length > 0 ? parts.join(" · ") : `${files.length} files`;
  }

  function setBadge(node, label, variant) {
    node.textContent = label;
    node.className = `badge badge-${variant}`;
  }

  function collectorStatusMeta(status) {
    if (status === "ok") {
      return { label: "OK", variant: "ok" };
    }
    if (status === "degraded") {
      return { label: "Degraded", variant: "warn" };
    }
    return { label: "Unavailable", variant: "danger" };
  }

  function setNotice(node, message, variantOrDanger = false) {
    if (!node) {
      return;
    }
    if (!message) {
      node.textContent = "";
      node.className = "alert-banner hidden";
      return;
    }
    node.textContent = message;
    if (variantOrDanger === true || variantOrDanger === "danger") {
      node.className = "alert-banner alert-danger";
    } else if (variantOrDanger === "ok") {
      node.className = "alert-banner alert-ok";
    } else {
      node.className = "alert-banner";
    }
  }

  function formatBytes(bytes) {
    if (bytes === null || bytes === undefined || Number.isNaN(Number(bytes))) {
      return "N/A";
    }
    const units = ["B", "KiB", "MiB", "GiB", "TiB"];
    let value = Number(bytes);
    let idx = 0;
    while (value >= 1024 && idx < units.length - 1) {
      value /= 1024;
      idx += 1;
    }
    const decimals = idx >= 3 ? 2 : idx >= 1 ? 1 : 0;
    return `${value.toFixed(decimals)} ${units[idx]}`;
  }

  function formatPercent(value) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) {
      return "N/A";
    }
    return `${Number(value).toFixed(1)}%`;
  }

  function formatDuration(seconds) {
    const total = Math.max(0, Math.floor(Number(seconds) || 0));
    const days = Math.floor(total / 86400);
    const hours = Math.floor((total % 86400) / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const secs = total % 60;
    if (days > 0) {
      return `${days}d ${hours}h`;
    }
    if (hours > 0) {
      return `${hours}h ${minutes}m`;
    }
    if (minutes > 0) {
      return `${minutes}m ${secs}s`;
    }
    return `${secs}s`;
  }

  function formatUptime(seconds) {
    if (
      seconds === null ||
      seconds === undefined ||
      typeof seconds === "boolean" ||
      seconds === ""
    ) {
      return "N/A";
    }
    const numeric = Number(seconds);
    if (!Number.isFinite(numeric) || numeric < 0) {
      return "N/A";
    }
    return formatDuration(numeric);
  }

  function renderFooter(dashboard) {
    if (els.footerGitCommit) {
      const commit =
        typeof dashboard?.git_commit === "string" && dashboard.git_commit.trim()
          ? dashboard.git_commit.trim()
          : "N/A";
      els.footerGitCommit.textContent = commit;
    }

    if (els.footerHostUptime) {
      const metrics = dashboard?.metrics;
      const uptimeSeconds = metrics ? metrics.uptime_seconds : null;
      const uptimeSource =
        metrics && typeof metrics.uptime_source === "string" && metrics.uptime_source.trim()
          ? metrics.uptime_source.trim()
          : null;

      els.footerHostUptime.textContent = formatUptime(uptimeSeconds);
      if (uptimeSource) {
        setCustomTooltip(els.footerHostUptime, `Source: ${uptimeSource}`);
        els.footerHostUptime.setAttribute("tabindex", "0");
      } else {
        setCustomTooltip(els.footerHostUptime, null);
        els.footerHostUptime.removeAttribute("tabindex");
      }
    }
  }

  function formatTimestamp(isoString) {
    if (!isoString) {
      return "—";
    }
    const parsed = new Date(isoString);
    if (Number.isNaN(parsed.getTime())) {
      return isoString;
    }
    return parsed.toLocaleString(undefined, {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    });
  }

  function progressLevel(percent) {
    if (percent >= 90) {
      return "level-danger";
    }
    if (percent >= 75) {
      return "level-warn";
    }
    return "";
  }

  function cpuProgressLevel(percent) {
    const value = Number(percent);
    if (!Number.isFinite(value) || value < 70) {
      return "";
    }
    if (value > 90) {
      return "level-danger";
    }
    return "level-warn";
  }

