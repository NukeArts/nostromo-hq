  function stripExtractedWrappers(text, marker) {
    if (!text.includes(marker)) {
      return text;
    }
    const src = stripExtractedBackticks(text, marker);
    const out = [];
    const stack = [];
    const mLen = marker.length;
    let i = 0;

    while (i < src.length) {
      if (src.startsWith(marker, i)) {
        out.push(marker);
        if (stack.length > 0) {
          stack[stack.length - 1].hasMarker = true;
        }
        i += mLen;
        continue;
      }

      const ch = src[i];
      if (ch === "(" || ch === "[") {
        stack.push({
          closeCh: ch === "(" ? ")" : "]",
          outStart: out.length,
          hasMarker: false,
          hasNonFiller: false,
        });
        out.push(ch);
        i += 1;
        continue;
      }

      if (
        (ch === ")" || ch === "]") &&
        stack.length > 0 &&
        stack[stack.length - 1].closeCh === ch
      ) {
        const frame = stack.pop();
        if (frame.hasMarker && !frame.hasNonFiller) {
          out.length = frame.outStart;
          out.push(marker);
          if (stack.length > 0) {
            stack[stack.length - 1].hasMarker = true;
          }
        } else {
          out.push(ch);
          if (stack.length > 0) {
            if (frame.hasMarker) {
              stack[stack.length - 1].hasMarker = true;
            }
            stack[stack.length - 1].hasNonFiller = true;
          }
        }
        i += 1;
        continue;
      }

      if (isActivityWordChar(ch)) {
        let j = i + 1;
        while (j < src.length && isActivityWordChar(src[j])) {
          j += 1;
        }
        const word = src.slice(i, j);
        out.push(word);
        if (stack.length > 0 && !ACTIVITY_WRAPPER_FILLER_WORDS.has(word.toLowerCase())) {
          stack[stack.length - 1].hasNonFiller = true;
        }
        i = j;
        continue;
      }

      out.push(ch);
      if (stack.length > 0 && !ACTIVITY_WRAPPER_SEP_CHARS.has(ch)) {
        stack[stack.length - 1].hasNonFiller = true;
      }
      i += 1;
    }

    return out.join("");
  }

  function escapeActivityRegExp(str) {
    return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function cleanExtractedActivitySummary(marked, marker) {
    let s = stripExtractedWrappers(marked, marker);
    const m = escapeActivityRegExp(marker);

    const adjacentMarkerRe = new RegExp(`${m}[ \\t+,&/|·>→\\-]*${m}`, "g");
    const openFillerSepRe = new RegExp(
      `([(\\[])[ \\t]*(?:base|commit|sha|ref)[ \\t]+${m}[ \\t,;:+&\\-–—/|·]+`,
      "gi"
    );
    const openSepRe = new RegExp(`([(\\[])[ \\t]*${m}[ \\t,;:+&\\-–—/|·]+`, "g");
    const closeSepRe = new RegExp(`[ \\t,;+&\\-–—/|·]+${m}[ \\t]*([)\\]])`, "g");
    const clauseSepAfterRe = new RegExp(`([:;])[ \\t]*${m}[ \\t,;+&/|·]+`, "g");
    const commaMarkerCommaRe = new RegExp(`([,;])[ \\t]*${m}[ \\t]*\\1`, "g");
    const commaMarkerSemiRe = new RegExp(`,[ \\t]*${m}[ \\t]*;`, "g");
    const semiMarkerCommaRe = new RegExp(`;[ \\t]*${m}[ \\t]*,`, "g");
    const conjBeforeEndRe = new RegExp(
      `[ \\t]*[+&][ \\t]*${m}(?=[ \\t]*(?:[.;,)?!\\]]|$))`,
      "g"
    );
    const trailingSepBeforeDotRe = new RegExp(
      `[ \\t]*[,;:+&\\-–—][ \\t]*${m}(?=[ \\t]*\\.(?:$|[\\s)\\]]))`,
      "g"
    );
    const danglingPrepRe = new RegExp(
      `(^|[ \\t(\\[])(?:of|for|on|at|from)[ \\t]+${m}(?=[ \\t]*(?:[:;,.)\\]—–]|\\n|$|(?:\\b(?:on|in|at|for|of|with|from|to)\\b)))`,
      "gi"
    );
    const leadingMarkerRe = new RegExp(
      `^[ \\t]*${m}[ \\t:;,+&|·/—–>→]*(?:-(?=[ \\t]|$))?[ \\t]*`,
      "g"
    );
    const trailingMarkerRe = new RegExp(`[ \\t:;,+&|·/—–>→]*${m}[ \\t]*$`, "g");

    for (let pass = 0; pass < 4; pass += 1) {
      const prev = s;
      s = stripExtractedWrappers(s, marker);
      s = s.replace(adjacentMarkerRe, marker);
      s = s.replace(openFillerSepRe, "$1");
      s = s.replace(openSepRe, "$1");
      s = s.replace(closeSepRe, "$1");
      s = s.replace(clauseSepAfterRe, "$1 ");
      s = s.replace(commaMarkerCommaRe, "$1");
      s = s.replace(commaMarkerSemiRe, ";");
      s = s.replace(semiMarkerCommaRe, ";");
      s = s.replace(conjBeforeEndRe, marker);
      s = s.replace(trailingSepBeforeDotRe, marker);
      s = s.replace(danglingPrepRe, `$1${marker}`);
      s = s.replace(leadingMarkerRe, "");
      s = s.replace(trailingMarkerRe, "");
      if (s === prev) {
        break;
      }
    }

    s = s.split(marker).join(" ");
    const cleanedLines = [];
    const rawLines = s.split("\n");
    for (let i = 0; i < rawLines.length; i += 1) {
      let line = rawLines[i]
        .replace(/[ \t]{2,}/g, " ")
        .replace(/[ \t]+([,;:])/g, "$1")
        .replace(/[ \t]+(\.(?=$|[\s)\]]))/g, "$1")
        .replace(/([(\[])[ \t]+/g, "$1")
        .replace(/[ \t]+([)\]])/g, "$1")
        .replace(/([:;])[ \t]*[,;]+/g, "$1")
        .replace(/,[ \t]*,/g, ",")
        .replace(/;[ \t]*;/g, ";")
        .trim();
      line = line.replace(/^(?:[:;,+&|·—–]|->|→|-(?=\s|$))+\s*/, "");
      line = line.replace(/\s*(?:[:;,+&|·—–]|->|→|(?<=\s)-)+$/, "");
      line = line.trim();
      if (line && ACTIVITY_MEANINGFUL_CHAR_RE.test(line)) {
        cleanedLines.push(line);
      }
    }

    return cleanedLines.join("\n").trim();
  }

  function parseActivityNoteParts(rawText) {
    const text = rawText === null || rawText === undefined ? "" : String(rawText);
    if (!text.trim()) {
      return { leadTicket: null, summary: "", shas: [], tests: [] };
    }
    let marker = "\uE000";
    while (text.includes(marker)) {
      marker += "0";
    }

    let leadTicket = null;
    const shas = [];
    const seenShas = new Set();
    const tests = [];
    const seenTests = new Set();

    RUN_NOTE_TOKEN_RE.lastIndex = 0;
    let lastIdx = 0;
    let marked = "";
    let match = RUN_NOTE_TOKEN_RE.exec(text);
    while (match !== null) {
      const startIdx = match.index;
      const tokenText = match[0];
      const endIdx = startIdx + tokenText.length;
      const tokenClass = classifyRunNoteToken(tokenText);

      if (startIdx > lastIdx) {
        marked += text.slice(lastIdx, startIdx);
      }

      let extracted = false;
      if (tokenClass === "note-token note-token-ticket") {
        if (isStandaloneActivityTicket(text, startIdx, endIdx)) {
          if (leadTicket === null) {
            leadTicket = tokenText;
            extracted = true;
          } else if (leadTicket === tokenText) {
            extracted = true;
          }
        }
      } else if (tokenClass === "note-token note-token-sha") {
        if (!seenShas.has(tokenText)) {
          seenShas.add(tokenText);
          shas.push(tokenText);
        }
        extracted = true;
      } else if (
        tokenClass === "note-token note-token-tests" ||
        tokenClass === "note-token note-token-tests-partial"
      ) {
        if (!seenTests.has(tokenText)) {
          seenTests.add(tokenText);
          tests.push({ text: tokenText, cls: tokenClass });
        }
        extracted = true;
      }

      marked += extracted ? marker : tokenText;
      lastIdx = endIdx;
      match = RUN_NOTE_TOKEN_RE.exec(text);
    }

    if (lastIdx < text.length) {
      marked += text.slice(lastIdx);
    }

    const summary = cleanExtractedActivitySummary(marked, marker);
    return { leadTicket, summary, shas, tests };
  }

  function buildActivityNoteRow(
    normalizedText,
    { textClass = "note-text", clampClass = "", isExpanded = false, project = "" } = {}
  ) {
    const parts = parseActivityNoteParts(normalizedText);
    const hasMeta = parts.shas.length > 0 || parts.tests.length > 0;
    let summaryText = parts.summary;
    if (!parts.leadTicket && !summaryText && !hasMeta) {
      summaryText = normalizedText;
    }
    const hasMain = Boolean(parts.leadTicket || summaryText);

    const rowClasses = ["note-activity-row"];
    if (!hasMain && hasMeta) {
      rowClasses.push("is-meta-only");
    }
    if (isExpanded) {
      rowClasses.push("hidden");
    }
    const rowEl = el("div", rowClasses.join(" "));
    let proseEl = null;

    if (hasMain) {
      const mainEl = el("div", "note-activity-main");
      const proseClasses = [textClass, "note-activity-prose"];
      if (clampClass && !isExpanded) {
        proseClasses.push(clampClass);
      }
      if (isExpanded) {
        proseClasses.push("hidden");
      }
      proseEl = el("p", proseClasses.join(" "));
      if (parts.leadTicket) {
        proseEl.appendChild(
          createTicketJumpToken(parts.leadTicket, { extraClasses: "note-lead-ticket" })
        );
      }
      if (summaryText) {
        const jumpFrag = buildInteractiveJumpFragment(summaryText, { project });
        if (jumpFrag) {
          const summarySpan = el("span", "note-summary-text");
          summarySpan.appendChild(jumpFrag);
          proseEl.appendChild(summarySpan);
        } else {
          proseEl.appendChild(el("span", "note-summary-text", summaryText));
        }
      }
      mainEl.appendChild(proseEl);
      rowEl.appendChild(mainEl);
    } else if (clampClass && !isExpanded) {
      rowEl.classList.add(clampClass);
    }

    if (hasMeta) {
      const metaEl = el("div", "note-activity-meta");
      for (let i = 0; i < parts.shas.length; i += 1) {
        metaEl.appendChild(el("code", "note-token note-token-sha", parts.shas[i]));
      }
      for (let i = 0; i < parts.tests.length; i += 1) {
        metaEl.appendChild(el("code", parts.tests[i].cls, parts.tests[i].text));
      }
      rowEl.appendChild(metaEl);
    }

    return { rowEl, proseEl };
  }

  function createClampableNote({
    text,
    fallback = "—",
    clampLines = NOTE_CLAMP_2_LINES,
    maxChars = NOTE_CLAMP_2_CHARS,
    key = "",
    textClass = "note-text",
    noteIdPrefix = "note",
    activityRow = false,
    project = "",
  }) {
    const normalized = normalizeClampText(text);
    const wrap = el("div", "clampable-block");
    if (!normalized) {
      wrap.appendChild(el("p", `${textClass} is-fallback`, fallback));
      return wrap;
    }

    const tokenOptions = { project };
    const needsClamp = shouldClampText(normalized, maxChars, clampLines);
    if (needsClamp) {
      const clampClass = `is-clamped-${clampLines}`;
      const isExpanded = Boolean(key && state.expandedNotes.has(key));
      clampDomSeq += 1;
      const noteId = `${noteIdPrefix}-${shortHash(key || normalized)}-${clampDomSeq}`;

      const contentRegion = el("div", "note-content-region");
      contentRegion.id = noteId;

      let collapsedEl = null;
      let textEl = null;
      if (activityRow) {
        const built = buildActivityNoteRow(normalized, {
          textClass,
          clampClass,
          isExpanded,
          project,
        });
        collapsedEl = built.rowEl;
        textEl = built.proseEl || built.rowEl;
      } else {
        textEl = el(
          "p",
          isExpanded ? `${textClass} hidden` : `${textClass} ${clampClass}`
        );
        textEl.appendChild(renderRunNoteTokens(normalized, tokenOptions));
        collapsedEl = textEl;
      }

      const structuredEl = el("div", isExpanded ? "note-structured" : "note-structured hidden");
      let structuredBuilt = false;
      const ensureStructuredBuilt = () => {
        if (!structuredBuilt) {
          populateStructuredTelemetryNote(structuredEl, normalized, tokenOptions);
          structuredBuilt = true;
        }
      };
      if (isExpanded) {
        ensureStructuredBuilt();
      }

      contentRegion.appendChild(collapsedEl);
      contentRegion.appendChild(structuredEl);
      wrap.appendChild(contentRegion);

      const toggleBtn = el("button", "btn-text-toggle", isExpanded ? "Show less" : "Show more");
      toggleBtn.type = "button";
      toggleBtn.setAttribute("aria-expanded", String(isExpanded));
      toggleBtn.setAttribute("aria-controls", noteId);
      toggleBtn.addEventListener("click", () => {
        const currentlyExpanded = !textEl.classList.contains(clampClass);
        const nextExpanded = !currentlyExpanded;
        if (key) {
          setNoteExpanded(key, nextExpanded);
        }
        textEl.classList.toggle(clampClass, !nextExpanded);
        collapsedEl.classList.toggle("hidden", nextExpanded);
        if (collapsedEl !== textEl) {
          textEl.classList.toggle("hidden", nextExpanded);
        }
        if (nextExpanded) {
          ensureStructuredBuilt();
        }
        structuredEl.classList.toggle("hidden", !nextExpanded);
        toggleBtn.textContent = nextExpanded ? "Show less" : "Show more";
        toggleBtn.setAttribute("aria-expanded", String(nextExpanded));
      });
      wrap.appendChild(toggleBtn);
    } else if (activityRow) {
      const built = buildActivityNoteRow(normalized, {
        textClass,
        clampClass: "",
        isExpanded: false,
        project,
      });
      wrap.appendChild(built.rowEl);
    } else {
      const textEl = el("p", textClass);
      textEl.appendChild(renderRunNoteTokens(normalized, tokenOptions));
      wrap.appendChild(textEl);
    }

    return wrap;
  }

  function shouldClampMarkdown(rawText, maxChars, maxLines) {
    const normalized = normalizeClampText(rawText);
    if (!normalized) {
      return false;
    }
    if (shouldClampText(normalized, maxChars, maxLines)) {
      return true;
    }
    const lines = normalized.split("\n");
    let listItems = 0;
    let blockCount = 0;
    let inNonEmptyBlock = false;
    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];
      if (!line.trim()) {
        inNonEmptyBlock = false;
        continue;
      }
      if (!inNonEmptyBlock) {
        blockCount += 1;
        inNonEmptyBlock = true;
      }
      if (MD_FENCE_OPEN_RE.test(line) || isMarkdownTableStart(lines, i)) {
        return true;
      }
      if (parseMarkdownListItem(line) !== null) {
        listItems += 1;
        if (listItems >= 3) {
          return true;
        }
      }
    }
    return blockCount >= 3 || (blockCount >= 2 && normalized.length > Math.floor(maxChars * 0.65));
  }

  function applyClampToMarkdownElement(
    bodyEl,
    toggleContainer,
    {
      text,
      fallback = "—",
      clampClass = "md-clamped-desc",
      maxLines = DESC_CLAMP_3_LINES,
      maxChars = DESC_CLAMP_3_CHARS,
      key = "",
    }
  ) {
    if (!bodyEl) {
      return;
    }
    const normalized = normalizeClampText(text);
    const needsClamp = normalized ? shouldClampMarkdown(normalized, maxChars, maxLines) : false;
    const isExpanded = Boolean(
      needsClamp && key && state.expandedNotes && state.expandedNotes.has(key)
    );
    const makeFingerprint = (expandedFlag) =>
      [
        key || "",
        normalized,
        fallback || "",
        clampClass || "",
        String(maxLines),
        String(maxChars),
        needsClamp ? (expandedFlag ? "1" : "0") : "n",
      ].join("\u0000");
    const nextFingerprint = makeFingerprint(isExpanded);
    const prevFingerprint =
      typeof bodyEl.getAttribute === "function"
        ? bodyEl.getAttribute("data-render-fingerprint")
        : null;
    const hasRenderedChildren = Boolean(
      (bodyEl.childNodes && bodyEl.childNodes.length > 0) ||
      (bodyEl.children && bodyEl.children.length > 0)
    );
    if (prevFingerprint === nextFingerprint && hasRenderedChildren) {
      return;
    }

    const swapChildren =
      typeof replaceNodeChildren === "function"
        ? replaceNodeChildren
        : (target, ...nodes) => {
          if (!target) {
            return;
          }
          if (typeof target.replaceChildren === "function") {
            target.replaceChildren(...nodes);
          } else {
            if (target === bodyEl) {
              clearNode(bodyEl);
            } else if (target === toggleContainer) {
              clearNode(toggleContainer);
            } else {
              clearNode(target);
            }
            for (const child of nodes) {
              if (child !== null && child !== undefined) {
                target.appendChild(child);
              }
            }
          }
        };

    bodyEl.classList.remove(
      "md-clamped-desc",
      "md-clamped-msg",
      "is-clamped-1",
      "is-clamped-2",
      "is-clamped-3",
      "is-clamped-4"
    );
    bodyEl.classList.add("md-prose");

    if (!normalized) {
      if (typeof bodyEl.replaceChildren === "function") {
        swapChildren(bodyEl, el("p", "md-empty", fallback));
      } else {
        clearNode(bodyEl);
        bodyEl.appendChild(el("p", "md-empty", fallback));
      }
      if (toggleContainer) {
        swapChildren(toggleContainer);
      }
      if (typeof bodyEl.setAttribute === "function") {
        bodyEl.setAttribute("data-render-fingerprint", nextFingerprint);
      }
      return;
    }

    bodyEl.classList.add("md-prose");
    swapChildren(bodyEl, renderMarkdownToFragment(normalized, fallback));
    if (typeof bodyEl.setAttribute === "function") {
      bodyEl.setAttribute("data-render-fingerprint", nextFingerprint);
    }
    if (!needsClamp) {
      if (toggleContainer) {
        swapChildren(toggleContainer);
      }
      return;
    }

    bodyEl.classList.toggle(clampClass, !isExpanded);

    if (toggleContainer) {
      const toggleBtn = el("button", "btn-text-toggle", isExpanded ? "Show less" : "Show more");
      toggleBtn.type = "button";
      toggleBtn.setAttribute("aria-expanded", String(isExpanded));
      if (bodyEl.id) {
        toggleBtn.setAttribute("aria-controls", bodyEl.id);
      }
      toggleBtn.addEventListener("click", () => {
        const currentlyExpanded = !bodyEl.classList.contains(clampClass);
        const nextExpanded = !currentlyExpanded;
        if (key) {
          setNoteExpanded(key, nextExpanded);
        }
        bodyEl.classList.toggle(clampClass, !nextExpanded);
        toggleBtn.textContent = nextExpanded ? "Show less" : "Show more";
        toggleBtn.setAttribute("aria-expanded", String(nextExpanded));
        if (typeof bodyEl.setAttribute === "function") {
          bodyEl.setAttribute("data-render-fingerprint", makeFingerprint(nextExpanded));
        }
      });
      swapChildren(toggleContainer, toggleBtn);
    }
  }

  const LEGACY_DIALOGUE_MIN_CHARS = 220;
  const LEGACY_SENTENCE_ABBREV_RE =
    /(?:^|[\s(/])(?:e\.g|i\.e|vs|etc|fig|no|dr|mr|mrs|ms|prof|sr|jr|st|dept|est|approx|misc|inc|ltd|corp|v\d+(?:\.\d+)*)$/i;
  const LEGACY_URL_SCHEME_BEFORE_COLON_RE = /(?:^|[\s(\[])(?:https?|ftp|file|mailto)$/i;

  const DIALOGUE_BARE_TOKEN_RE =
    /(?<![A-Za-z0-9_./-])(?:feat|fix|task|chore)\/[A-Za-z0-9_.-]+|(?<![A-Za-z0-9_./-])(?:\.agent-board|src|tests)\/[A-Za-z0-9_./-]+|(?<![A-Za-z0-9_./-])(?:SPEC|DESIGN|DEV_HANDOFF|QA_REPORT|UI_GRADE)\.md(?![A-Za-z0-9_/-]|\.[A-Za-z0-9_])|(?<![A-Za-z0-9_-])--[a-z][a-z0-9-]*[a-z0-9](?![A-Za-z0-9_-])|(?<![A-Za-z0-9_/-])TKT-\d+(?![A-Za-z0-9_-])|(?<![.#/_A-Za-z0-9-])(?=[0-9a-f]{7}(?!\.\w|[A-Za-z0-9_-]))(?=[0-9a-f]{0,6}[0-9])(?=[0-9a-f]{0,6}[a-f])[0-9a-f]{7}|(?<![A-Za-z0-9_./-])\d+\/\d+(?!\.\w|[A-Za-z0-9_/-])/g;
  const DIALOGUE_BRANCH_RE = /^(?:feat|fix|task|chore)\/[A-Za-z0-9_.-]+$/;
  const DIALOGUE_PATH_RE = /^(?:\.agent-board|src|tests)\/[A-Za-z0-9_./-]+$/;
  const DIALOGUE_CSS_VAR_RE = /^--[a-z][a-z0-9-]*[a-z0-9]$/;
  const DIALOGUE_RATIO_RE = /^(\d+)\/(\d+)$/;
  const DIALOGUE_RATIO_NON_PASS_AFTER_RE =
    /^(?:[ \t)\]}>:,;–—-]*)(?:(?:baseline|pytest|unit|integration|e2e|tests?|checks?|cases?|runs?|specs?)[ \t]+){0,2}(?:fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?)\b/i;
  const DIALOGUE_TRAILING_PUNCT_RE = /[.,;:)\]]+$/;
  const DIALOGUE_TOKEN_SKIP_TAGS = new Set(["CODE", "PRE", "A", "BUTTON"]);
  const DIALOGUE_TOKEN_BLOCK_TAGS = new Set([
    "P",
    "LI",
    "DIV",
    "BLOCKQUOTE",
    "H1",
    "H2",
    "H3",
    "H4",
    "H5",
    "H6",
    "TD",
    "TH",
    "TR",
    "TABLE",
    "THEAD",
    "TBODY",
    "UL",
    "OL",
    "PRE",
    "HR",
    "BR",
    "SECTION",
    "ARTICLE",
  ]);
  const DIALOGUE_TRAILING_CONTEXT_MAX_CHARS = 80;

  function advanceBalancedBacktick(text, index, runsByLen) {
    let runEnd = index + 1;
    while (runEnd < text.length && text[runEnd] === "`") {
      runEnd += 1;
    }
    const closePos = findNextBacktickRun(runsByLen, runEnd - index, runEnd);
    return closePos !== -1 ? closePos + (runEnd - index) - 1 : runEnd - 1;
  }

  function isLegacyDialogueBrick(rawText) {
    const normalized = normalizeClampText(rawText);
    if (!normalized || normalized.length <= LEGACY_DIALOGUE_MIN_CHARS) {
      return false;
    }
    if (/\n[ \t]*\n/.test(normalized)) {
      return false;
    }
    const lines = normalized.split("\n");
    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];
      if (
        MD_HEADING_RE.test(line) ||
        parseMarkdownListItem(line) !== null ||
        MD_FENCE_OPEN_RE.test(line) ||
        MD_BLOCKQUOTE_RE.test(line) ||
        MD_HR_RE.test(line) ||
        isMarkdownTableStart(lines, i)
      ) {
        return false;
      }
    }
    return true;
  }

  function cleanLegacyClause(text) {
    const cleaned = String(text || "")
      .trim()
      .replace(/^[:;,\s]+/, "")
      .replace(/[;,\s]+$/, "")
      .trim();
    return cleaned && /[\p{L}\p{N}]/u.test(cleaned) ? cleaned : "";
  }

  function findTopLevelClauseColon(text) {
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    let parenDepth = 0;
    let bracketDepth = 0;
    for (let i = 0; i < text.length - 1; i += 1) {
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
        ch === ":" &&
        parenDepth === 0 &&
        bracketDepth === 0 &&
        i >= 4 &&
        text[i + 1] === " "
      ) {
        const prefix = text.slice(0, i);
        if (/[\p{L}\p{N}]/u.test(prefix) && !LEGACY_URL_SCHEME_BEFORE_COLON_RE.test(prefix)) {
          return i;
        }
      }
    }
    return -1;
  }

  function splitBalancedSemicolons(text) {
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    const clauses = [];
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
      } else if (ch === ";" && parenDepth === 0 && bracketDepth === 0) {
        const cleaned = cleanLegacyClause(text.slice(start, i));
        if (cleaned) {
          clauses.push(cleaned);
        }
        start = i + 1;
      }
    }
    if (start < text.length) {
      const cleaned = cleanLegacyClause(text.slice(start));
      if (cleaned) {
        clauses.push(cleaned);
      }
    }
    return clauses;
  }

