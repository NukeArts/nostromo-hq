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

