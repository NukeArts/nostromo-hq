  function unwrapVerdictParenthetical(text) {
    const match = NOTE_VERDICT_PAREN_RE.exec(text);
    if (!match) {
      return null;
    }
    const openIdx = match[0].length - 1;
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    let depth = 0;
    let closeIdx = -1;
    for (let i = openIdx; i < text.length; i += 1) {
      const ch = text[i];
      if (ch === "`") {
        let runEnd = i + 1;
        while (runEnd < text.length && text[runEnd] === "`") {
          runEnd += 1;
        }
        const closePos = findNextBacktickRun(runsByLen, runEnd - i, runEnd);
        i = closePos !== -1 ? closePos + (runEnd - i) - 1 : runEnd - 1;
        continue;
      }
      if (ch === "(") {
        depth += 1;
      } else if (ch === ")") {
        depth -= 1;
        if (depth === 0) {
          closeIdx = i;
          break;
        }
      }
    }
    if (closeIdx === -1) {
      return null;
    }
    const inner = text.slice(openIdx + 1, closeIdx).trim();
    if (!inner || !/[A-Za-z0-9]/.test(inner)) {
      return null;
    }
    const trailing = text
      .slice(closeIdx + 1)
      .trim()
      .replace(/^[.;:\s]+/, "")
      .trim();

    let bullets = splitTopLevelClauses(inner, ";");
    if (bullets.length <= 1) {
      bullets = splitTopLevelClauses(inner, ".");
    }
    if (bullets.length === 0) {
      bullets = [inner];
    }

    if (trailing && /[A-Za-z0-9]/.test(trailing)) {
      let trailingClauses = splitTopLevelClauses(trailing, ";");
      if (trailingClauses.length <= 1) {
        trailingClauses = splitTopLevelClauses(trailing, ".");
      }
      if (trailingClauses.length > 0) {
        bullets = bullets.concat(trailingClauses);
      } else {
        bullets.push(trailing);
      }
    }

    return {
      verdict: match[1],
      bullets,
    };
  }

  function parseTelemetryNoteClauses(normalizedText) {
    const colonIdx = findFirstTopLevelColon(normalizedText);
    if (colonIdx !== -1) {
      let lead = normalizedText.slice(0, colonIdx).trim();
      let rest = normalizedText.slice(colonIdx + 1).trim();
      if (rest) {
        const unwrapped = unwrapVerdictParenthetical(rest);
        if (unwrapped) {
          lead = `${lead}: ${unwrapped.verdict}`;
          return { lead, bullets: unwrapped.bullets };
        }
        const verdictSentenceMatch = NOTE_VERDICT_SENTENCE_RE.exec(rest);
        if (verdictSentenceMatch) {
          const remaining = rest.slice(verdictSentenceMatch[0].length).trim();
          if (remaining) {
            lead = `${lead}: ${verdictSentenceMatch[1]}`;
            rest = remaining;
          }
        }
        let clauses = splitTopLevelClauses(rest, ";");
        if (clauses.length <= 1) {
          clauses = splitTopLevelClauses(rest, ".");
        }
        if (clauses.length >= 2) {
          const firstWord = clauses[0].replace(/\.$/, "");
          if (/^(?:PASS|FAIL|OK|ERROR|WARN)$/i.test(firstWord)) {
            lead = `${lead}: ${firstWord}`;
            return { lead, bullets: clauses.slice(1) };
          }
          return { lead, bullets: clauses };
        }
        if (clauses.length === 1) {
          return { lead, bullets: [clauses[0]] };
        }
      }
    }

    let clauses = splitTopLevelClauses(normalizedText, ";");
    if (clauses.length <= 1) {
      clauses = splitTopLevelClauses(normalizedText, ".");
    }
    if (clauses.length >= 2) {
      return { lead: clauses[0], bullets: clauses.slice(1) };
    }
    return { lead: clauses[0] || normalizedText, bullets: [] };
  }

  const RUN_NOTE_TOKEN_RE =
    /(?<![A-Za-z0-9_/-])TKT-\d+(?![A-Za-z0-9_/-])|(?<![A-Za-z0-9_./-])(?:\.agent-board\/)?(?:SPEC|DESIGN|DEV_HANDOFF|QA_REPORT|UI_GRADE)\.md(?![A-Za-z0-9_/-]|\.[A-Za-z0-9_])|(?<![=./_-])\b\d+\/\d+[ \t]+(?:pytest(?:[ \t]+tests?)?(?:[ \t]+(?:pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?))?|tests?(?:[ \t]+(?:pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?))?|pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?)\b|(?<![=./_-])\b\d+[ \t]+(?:pytest[ \t]+tests?(?:[ \t]+(?:pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?))?|pytest[ \t]+(?:fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?)|tests(?:[ \t]+(?:pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?))?|test[ \t]+(?:pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?))\b|(?<![#/_-])\b(?=[0-9a-f]{7}\b)(?=[0-9a-f]{0,6}[0-9])(?=[0-9a-f]{0,6}[a-f])[0-9a-f]{7}\b/g;
  const RUN_NOTE_TICKET_RE = /^TKT-\d+$/;
  const RUN_NOTE_SHA_RE = /^(?=[0-9a-f]{7}$)(?=[0-9a-f]{0,6}[0-9])(?=[0-9a-f]{0,6}[a-f])[0-9a-f]{7}$/;
  const RUN_NOTE_RATIO_PREFIX_RE = /^(\d+)\/(\d+)[ \t]+/;
  const RUN_NOTE_COUNT_PREFIX_RE = /^(\d+)[ \t]+/;
  const RUN_NOTE_NON_PASS_RE = /\b(?:fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?)\b/i;
  const BOARD_ARTIFACT_META = Object.assign(Object.create(null), {
    "SPEC.md": { filename: "SPEC.md", role: "boss", label: "Boss" },
    "DESIGN.md": { filename: "DESIGN.md", role: "ui-designer", label: "UI-Designer" },
    "DEV_HANDOFF.md": { filename: "DEV_HANDOFF.md", role: "dev", label: "Dev" },
    "QA_REPORT.md": { filename: "QA_REPORT.md", role: "qa", label: "QA" },
    "UI_GRADE.md": { filename: "UI_GRADE.md", role: "ui-grader", label: "UI-Grader" },
  });
  const BOARD_ARTIFACT_EXACT_RE =
    /^(?:\.agent-board\/)?(SPEC\.md|DESIGN\.md|DEV_HANDOFF\.md|QA_REPORT\.md|UI_GRADE\.md)$/;
  const INLINE_JUMP_TOKEN_RE =
    /(?<![A-Za-z0-9_./-])(?:\.agent-board\/)?(?:SPEC|DESIGN|DEV_HANDOFF|QA_REPORT|UI_GRADE)\.md(?![A-Za-z0-9_/-]|\.[A-Za-z0-9_])|(?<![A-Za-z0-9_/-])TKT-\d+(?![A-Za-z0-9_/-])/g;

  function resolveBoardArtifactTarget(tokenText) {
    const match = BOARD_ARTIFACT_EXACT_RE.exec(String(tokenText || "").trim());
    if (!match) {
      return null;
    }
    const meta = BOARD_ARTIFACT_META[match[1]];
    if (!meta) {
      return null;
    }
    const uiDesignerMissing =
      (typeof VALID_TABS !== "undefined" &&
        VALID_TABS &&
        typeof VALID_TABS.has === "function" &&
        !VALID_TABS.has("ui-designer")) ||
      (typeof els !== "undefined" &&
        els &&
        els.tabPanels &&
        !els.tabPanels["ui-designer"]);
    if (meta.role === "ui-designer" && uiDesignerMissing) {
      return { filename: meta.filename, role: "boss", label: "Boss" };
    }
    return meta;
  }

  function isValidBoardArtifactBoundary(text, startIdx, tokenLength) {
    const prevChar = startIdx > 0 ? text[startIdx - 1] : "";
    if (prevChar && /[A-Za-z0-9_./-]/.test(prevChar)) {
      return false;
    }
    const after = text.slice(startIdx + tokenLength);
    if (!after) {
      return true;
    }
    if (/^[A-Za-z0-9_/-]/.test(after) || /^\.[A-Za-z0-9_]/.test(after)) {
      return false;
    }
    return true;
  }

  function isStandaloneActivityTicket(text, startIdx, endIdx) {
    const prevChar = startIdx > 0 ? text[startIdx - 1] : "";
    const nextChar = endIdx < text.length ? text[endIdx] : "";
    if (prevChar === "/" || prevChar === "_" || prevChar === "-") {
      return false;
    }
    if (nextChar === "/" || nextChar === "_") {
      return false;
    }
    if (nextChar === "-" && endIdx + 1 < text.length && /[A-Za-z0-9]/.test(text[endIdx + 1])) {
      return false;
    }
    return true;
  }

  function createTicketJumpToken(tokenText, { extraClasses = "" } = {}) {
    const normalizedKey = String(tokenText || "").trim().toUpperCase();
    const classes = ["note-token", "note-token-ticket", "note-token-link"];
    if (extraClasses) {
      classes.push(extraClasses);
    }
    const btn = el("button", classes.join(" "), tokenText);
    btn.type = "button";
    const tooltipText = `Open ${normalizedKey} in Boss tab`;
    if (typeof btn.setAttribute === "function") {
      btn.setAttribute("data-ticket-key", normalizedKey);
    }
    if (typeof setCustomTooltip === "function") {
      setCustomTooltip(btn, tooltipText, tooltipText);
    } else if (typeof btn.setAttribute === "function") {
      btn.setAttribute("data-tooltip", tooltipText);
      btn.setAttribute("aria-label", tooltipText);
    }
    if (typeof btn.addEventListener === "function") {
      btn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") {
          event.stopPropagation();
        }
        if (typeof hideDarkTooltip === "function") {
          hideDarkTooltip();
        }
        if (typeof navigateToTicketKey === "function") {
          void navigateToTicketKey(normalizedKey);
        }
      });
    }
    return btn;
  }

  function createArtifactJumpToken(tokenText, { project = "" } = {}) {
    const target = resolveBoardArtifactTarget(tokenText);
    if (!target) {
      return el("code", "md-inline-code", tokenText);
    }
    const trimmedProject = typeof project === "string" ? project.trim() : "";
    const btn = el("button", "note-token note-token-artifact note-token-link", tokenText);
    btn.type = "button";
    const tooltipText = trimmedProject
      ? `Open ${target.filename} for ${trimmedProject} in ${target.label} tab`
      : `Open ${target.filename} in ${target.label} tab`;
    if (typeof btn.setAttribute === "function") {
      btn.setAttribute("data-artifact", target.filename);
      if (trimmedProject) {
        btn.setAttribute("data-project", trimmedProject);
      }
    }
    if (typeof setCustomTooltip === "function") {
      setCustomTooltip(btn, tooltipText, tooltipText);
    } else if (typeof btn.setAttribute === "function") {
      btn.setAttribute("data-tooltip", tooltipText);
      btn.setAttribute("aria-label", tooltipText);
    }
    if (typeof btn.addEventListener === "function") {
      btn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") {
          event.stopPropagation();
        }
        if (typeof hideDarkTooltip === "function") {
          hideDarkTooltip();
        }
        if (typeof navigateToBoardArtifact === "function") {
          navigateToBoardArtifact(target.filename, { project: trimmedProject });
        }
      });
    }
    return btn;
  }

  function appendBareJumpTokens(fragment, segment, options) {
    if (!segment) {
      return false;
    }
    const opts = options || {};
    INLINE_JUMP_TOKEN_RE.lastIndex = 0;
    let lastIdx = 0;
    let matchedAny = false;
    let match = INLINE_JUMP_TOKEN_RE.exec(segment);
    while (match !== null) {
      const startIdx = match.index;
      const tokenText = match[0];
      if (startIdx > lastIdx) {
        fragment.appendChild(document.createTextNode(segment.slice(lastIdx, startIdx)));
      }
      if (RUN_NOTE_TICKET_RE.test(tokenText)) {
        fragment.appendChild(createTicketJumpToken(tokenText));
        matchedAny = true;
      } else if (resolveBoardArtifactTarget(tokenText)) {
        fragment.appendChild(createArtifactJumpToken(tokenText, opts));
        matchedAny = true;
      } else {
        fragment.appendChild(document.createTextNode(tokenText));
      }
      lastIdx = startIdx + tokenText.length;
      match = INLINE_JUMP_TOKEN_RE.exec(segment);
    }
    if (lastIdx < segment.length) {
      fragment.appendChild(document.createTextNode(segment.slice(lastIdx)));
    }
    return matchedAny;
  }

  function buildInteractiveJumpFragment(text, options) {
    const str = String(text || "");
    if (
      !str ||
      typeof document === "undefined" ||
      !document ||
      typeof document.createDocumentFragment !== "function"
    ) {
      return null;
    }
    const opts = options || {};
    const fragment = document.createDocumentFragment();
    let matchedAny = false;

    if (str.includes("`") && typeof indexBacktickRuns === "function") {
      const runsByLen = indexBacktickRuns(str);
      let plainStart = 0;
      let i = 0;
      while (i < str.length) {
        if (str[i] === "`") {
          let runEnd = i + 1;
          while (runEnd < str.length && str[runEnd] === "`") {
            runEnd += 1;
          }
          const tickLen = runEnd - i;
          const closePos = findNextBacktickRun(runsByLen, tickLen, runEnd);
          if (closePos !== -1) {
            if (i > plainStart) {
              if (appendBareJumpTokens(fragment, str.slice(plainStart, i), opts)) {
                matchedAny = true;
              }
            }
            let codeText = str.slice(runEnd, closePos);
            if (
              codeText.length >= 2 &&
              codeText.startsWith(" ") &&
              codeText.endsWith(" ") &&
              codeText.trim().length > 0
            ) {
              codeText = codeText.slice(1, -1);
            }
            const trimmedCode = codeText.trim();
            if (RUN_NOTE_TICKET_RE.test(trimmedCode)) {
              fragment.appendChild(createTicketJumpToken(trimmedCode));
              matchedAny = true;
            } else if (resolveBoardArtifactTarget(trimmedCode)) {
              fragment.appendChild(createArtifactJumpToken(trimmedCode, opts));
              matchedAny = true;
            } else {
              fragment.appendChild(document.createTextNode(str.slice(i, closePos + tickLen)));
            }
            i = closePos + tickLen;
            plainStart = i;
            continue;
          }
          i = runEnd;
          continue;
        }
        i += 1;
      }
      if (plainStart < str.length) {
        if (appendBareJumpTokens(fragment, str.slice(plainStart), opts)) {
          matchedAny = true;
        }
      }
      return matchedAny ? fragment : null;
    }

    matchedAny = appendBareJumpTokens(fragment, str, opts);
    return matchedAny ? fragment : null;
  }

  function classifyRunNoteToken(token) {
    if (!token) {
      return "";
    }
    if (RUN_NOTE_TICKET_RE.test(token)) {
      return "note-token note-token-ticket";
    }
    if (resolveBoardArtifactTarget(token)) {
      return "note-token note-token-artifact";
    }
    if (RUN_NOTE_SHA_RE.test(token)) {
      return "note-token note-token-sha";
    }
    const hasNonPassOutcome = RUN_NOTE_NON_PASS_RE.test(token);
    const ratioMatch = RUN_NOTE_RATIO_PREFIX_RE.exec(token);
    if (ratioMatch) {
      if (hasNonPassOutcome) {
        return "note-token note-token-tests-partial";
      }
      const normPassed = ratioMatch[1].replace(/^0+/, "") || "0";
      const normTotal = ratioMatch[2].replace(/^0+/, "") || "0";
      return normTotal !== "0" && normPassed === normTotal
        ? "note-token note-token-tests"
        : "note-token note-token-tests-partial";
    }
    const countMatch = RUN_NOTE_COUNT_PREFIX_RE.exec(token);
    if (countMatch) {
      if (hasNonPassOutcome) {
        return "note-token note-token-tests-partial";
      }
      const normCount = countMatch[1].replace(/^0+/, "") || "0";
      return normCount !== "0"
        ? "note-token note-token-tests"
        : "note-token note-token-tests-partial";
    }
    return "";
  }

  function appendRunNoteTokens(fragment, segment, options) {
    if (!segment) {
      return;
    }
    const opts = options || {};
    RUN_NOTE_TOKEN_RE.lastIndex = 0;
    let lastIdx = 0;
    let match = RUN_NOTE_TOKEN_RE.exec(segment);
    while (match !== null) {
      const startIdx = match.index;
      const tokenText = match[0];
      if (startIdx > lastIdx) {
        fragment.appendChild(document.createTextNode(segment.slice(lastIdx, startIdx)));
      }
      const tokenClass = classifyRunNoteToken(tokenText);
      if (tokenClass === "note-token note-token-ticket") {
        fragment.appendChild(createTicketJumpToken(tokenText));
      } else if (tokenClass === "note-token note-token-artifact") {
        fragment.appendChild(createArtifactJumpToken(tokenText, opts));
      } else if (tokenClass) {
        fragment.appendChild(el("code", tokenClass, tokenText));
      } else {
        fragment.appendChild(document.createTextNode(tokenText));
      }
      lastIdx = startIdx + tokenText.length;
      match = RUN_NOTE_TOKEN_RE.exec(segment);
    }
    if (lastIdx < segment.length) {
      fragment.appendChild(document.createTextNode(segment.slice(lastIdx)));
    }
  }

  function renderRunNoteTokens(text, options) {
    const fragment = document.createDocumentFragment();
    if (text === null || text === undefined || text === "") {
      return fragment;
    }
    const str = String(text);
    const opts = options || {};
    if (str.includes("`") && typeof indexBacktickRuns === "function") {
      const runsByLen = indexBacktickRuns(str);
      let plainStart = 0;
      let i = 0;
      while (i < str.length) {
        if (str[i] === "`") {
          let runEnd = i + 1;
          while (runEnd < str.length && str[runEnd] === "`") {
            runEnd += 1;
          }
          const tickLen = runEnd - i;
          const closePos = findNextBacktickRun(runsByLen, tickLen, runEnd);
          if (closePos !== -1) {
            if (i > plainStart) {
              appendRunNoteTokens(fragment, str.slice(plainStart, i), opts);
            }
            let codeText = str.slice(runEnd, closePos);
            if (
              codeText.length >= 2 &&
              codeText.startsWith(" ") &&
              codeText.endsWith(" ") &&
              codeText.trim().length > 0
            ) {
              codeText = codeText.slice(1, -1);
            }
            const trimmedCode = codeText.trim();
            if (RUN_NOTE_TICKET_RE.test(trimmedCode)) {
              fragment.appendChild(createTicketJumpToken(trimmedCode));
            } else if (resolveBoardArtifactTarget(trimmedCode)) {
              fragment.appendChild(createArtifactJumpToken(trimmedCode, opts));
            } else {
              fragment.appendChild(document.createTextNode(str.slice(i, closePos + tickLen)));
            }
            i = closePos + tickLen;
            plainStart = i;
            continue;
          }
          i = runEnd;
          continue;
        }
        i += 1;
      }
      if (plainStart < str.length) {
        appendRunNoteTokens(fragment, str.slice(plainStart), opts);
      }
      return fragment;
    }
    appendRunNoteTokens(fragment, str, opts);
    return fragment;
  }

  function appendTechnicalTokenChips(fragment, plainSegment, options) {
    if (!plainSegment) {
      return;
    }
    const opts = options || {};
    NOTE_TECH_TOKEN_RE.lastIndex = 0;
    let lastIdx = 0;
    let match = NOTE_TECH_TOKEN_RE.exec(plainSegment);
    while (match !== null) {
      const startIdx = match.index;
      const rawMatch = match[0];
      if (startIdx > lastIdx) {
        appendRunNoteTokens(fragment, plainSegment.slice(lastIdx, startIdx), opts);
      }
      let tokenText = rawMatch;
      let trailingDots = "";
      while (tokenText.endsWith(".")) {
        trailingDots += ".";
        tokenText = tokenText.slice(0, -1);
      }
      if (tokenText) {
        const prevChar = startIdx > 0 ? plainSegment[startIdx - 1] : "";
        const tokenClass = classifyRunNoteToken(tokenText);
        const isBlockedSha =
          tokenClass === "note-token note-token-sha" &&
          (prevChar === "#" || prevChar === "/" || prevChar === "-" || prevChar === "_");
        if (isBlockedSha) {
          fragment.appendChild(document.createTextNode(tokenText));
        } else if (tokenClass === "note-token note-token-ticket") {
          if (isStandaloneActivityTicket(plainSegment, startIdx, startIdx + tokenText.length)) {
            fragment.appendChild(createTicketJumpToken(tokenText));
          } else {
            fragment.appendChild(document.createTextNode(tokenText));
          }
        } else if (tokenClass === "note-token note-token-artifact") {
          if (isValidBoardArtifactBoundary(plainSegment, startIdx, tokenText.length)) {
            fragment.appendChild(createArtifactJumpToken(tokenText, opts));
          } else {
            fragment.appendChild(document.createTextNode(tokenText));
          }
        } else if (tokenClass) {
          fragment.appendChild(el("code", tokenClass, tokenText));
        } else {
          fragment.appendChild(el("code", "md-inline-code", tokenText));
        }
      }
      if (trailingDots) {
        fragment.appendChild(document.createTextNode(trailingDots));
      }
      lastIdx = startIdx + rawMatch.length;
      match = NOTE_TECH_TOKEN_RE.exec(plainSegment);
    }
    if (lastIdx < plainSegment.length) {
      appendRunNoteTokens(fragment, plainSegment.slice(lastIdx), opts);
    }
  }

  function renderStructuredInlineTokens(text, options) {
    const fragment = document.createDocumentFragment();
    if (!text) {
      return fragment;
    }
    const opts = options || {};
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
            appendTechnicalTokenChips(fragment, text.slice(plainStart, i), opts);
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
          const trimmedCode = codeText.trim();
          if (RUN_NOTE_TICKET_RE.test(trimmedCode)) {
            fragment.appendChild(createTicketJumpToken(trimmedCode));
          } else if (resolveBoardArtifactTarget(trimmedCode)) {
            fragment.appendChild(createArtifactJumpToken(trimmedCode, opts));
          } else {
            fragment.appendChild(el("code", "md-inline-code", codeText));
          }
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
      appendTechnicalTokenChips(fragment, text.slice(plainStart), opts);
    }
    return fragment;
  }

  function populateStructuredTelemetryNote(container, normalizedText, options) {
    const opts = options || {};
    clearNode(container);
    container.classList.remove("md-prose");
    if (hasMultilineMarkdownStructure(normalizedText)) {
      container.classList.add("md-prose");
      container.appendChild(renderMarkdownToFragment(normalizedText, ""));
      if (typeof highlightDialogueTechnicalTokensInElement === "function") {
        highlightDialogueTechnicalTokensInElement(container, "", opts);
      }
      return;
    }
    const { lead, bullets } = parseTelemetryNoteClauses(normalizedText);
    const leadEl = el("p", "note-structured-lead");
    leadEl.appendChild(renderStructuredInlineTokens(lead, opts));
    container.appendChild(leadEl);

    if (bullets.length > 0) {
      const listEl = el("ul", "note-structured-list");
      for (const bullet of bullets) {
        const li = el("li");
        li.appendChild(renderStructuredInlineTokens(bullet, opts));
        listEl.appendChild(li);
      }
      container.appendChild(listEl);
    }
  }

  const ACTIVITY_WRAPPER_FILLER_WORDS = new Set([
    "base",
    "main",
    "commit",
    "vs",
    "from",
    "on",
    "at",
    "ref",
    "sha",
    "head",
    "merged",
    "branch",
    "ticket",
  ]);
  const ACTIVITY_WRAPPER_SEP_CHARS = new Set([
    " ",
    "\t",
    "+",
    ",",
    ";",
    "&",
    "|",
    "·",
    ":",
    "/",
    "-",
    "–",
    "—",
    ">",
    "→",
  ]);
  const ACTIVITY_MEANINGFUL_CHAR_RE = /[\p{L}\p{N}\p{Extended_Pictographic}]/u;

  function isActivityWordChar(ch) {
    const code = ch.charCodeAt(0);
    return (
      (code >= 48 && code <= 57) ||
      (code >= 65 && code <= 90) ||
      (code >= 97 && code <= 122) ||
      code === 95
    );
  }

  function stripExtractedBackticks(text, marker) {
    if (!text.includes("`") || !text.includes(marker)) {
      return text;
    }
    let out = "";
    let i = 0;
    while (i < text.length) {
      if (text[i] === "`") {
        const closeIdx = text.indexOf("`", i + 1);
        if (closeIdx !== -1) {
          const inner = text.slice(i + 1, closeIdx);
          if (inner.includes(marker)) {
            const rest = inner.split(marker).join("").trim();
            let sepOnly = true;
            for (let k = 0; k < rest.length; k += 1) {
              if (!ACTIVITY_WRAPPER_SEP_CHARS.has(rest[k])) {
                sepOnly = false;
                break;
              }
            }
            if (!rest || sepOnly) {
              out += marker;
              i = closeIdx + 1;
              continue;
            }
          }
          out += text.slice(i, closeIdx + 1);
          i = closeIdx + 1;
          continue;
        }
      }
      out += text[i];
      i += 1;
    }
    return out;
  }

