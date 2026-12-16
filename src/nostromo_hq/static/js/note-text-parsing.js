  const NOTE_TECH_TOKEN_RE =
    /uv run (?:pytest|ruff format --check|ruff format|ruff check|ruff)|Cache-Control:\s*no-cache|\b(?:feat|fix|task|chore)\/[A-Za-z0-9_.-]+|\b(?:UI-DEF|TKT|AC|QA|UI|DES|DEF)-\d+\b|\/(?:api|static)\/[A-Za-z0-9_./?=&%-]+|(?:\.agent-board|src|tests)\/[A-Za-z0-9_./-]+|\b(?:runs\.jsonl|app\.js|styles\.css|index\.html|SPEC\.md|DESIGN\.md|DEV_HANDOFF\.md|QA_REPORT\.md|UI_GRADE\.md)\b|\b(?=[0-9a-f]{7}\b)(?=[0-9a-f]*[0-9])(?=[0-9a-f]*[a-f])[0-9a-f]{7}\b/g;

  const NOTE_ABBREV_RE = /(?:^|[\s(])(?:e\.g|i\.e|vs|etc|fig|no|v\d+)$/i;
  const NOTE_VERDICT_PAREN_RE = /^(PASS|FAIL|OK|ERROR|WARN)\s*\(/i;
  const NOTE_VERDICT_SENTENCE_RE = /^(PASS|FAIL|OK|ERROR|WARN)\.\s+/i;

  function hasMultilineMarkdownStructure(text) {
    if (!text || !text.includes("\n")) {
      return false;
    }
    const lines = text.split("\n");
    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];
      if (
        MD_FENCE_OPEN_RE.test(line) ||
        MD_HEADING_RE.test(line) ||
        MD_BLOCKQUOTE_RE.test(line) ||
        parseMarkdownListItem(line) !== null ||
        isMarkdownTableStart(lines, i)
      ) {
        return true;
      }
    }
    return false;
  }

  function findFirstTopLevelColon(text) {
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    let parenDepth = 0;
    let bracketDepth = 0;
    const limit = Math.min(text.length - 1, 260);
    for (let i = 0; i < limit; i += 1) {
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
        i >= 10 &&
        text[i + 1] === " "
      ) {
        return i;
      }
    }
    return -1;
  }

  function splitTopLevelClauses(text, delimiterChar) {
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    const clauses = [];
    let parenDepth = 0;
    let bracketDepth = 0;
    let start = 0;

    const pushSlice = (endIdx) => {
      const cleaned = text
        .slice(start, endIdx)
        .trim()
        .replace(/^[;.\s]+/, "")
        .trim();
      if (cleaned && /[A-Za-z0-9]/.test(cleaned)) {
        clauses.push(cleaned);
      }
    };

    for (let i = 0; i < text.length; i += 1) {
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

      if (delimiterChar === ";" && ch === ";") {
        pushSlice(i);
        while (i + 1 < text.length && (text[i + 1] === ";" || text[i + 1] === " ")) {
          i += 1;
        }
        start = i + 1;
      } else if (delimiterChar === "." && ch === ".") {
        const prev = i > 0 ? text[i - 1] : "";
        const next = i + 1 < text.length ? text[i + 1] : "";
        if (prev === "." || next !== " ") {
          continue;
        }
        let nextWordIdx = i + 1;
        while (nextWordIdx < text.length && text[nextWordIdx] === " ") {
          nextWordIdx += 1;
        }
        if (nextWordIdx >= text.length) {
          continue;
        }
        const nextChar = text[nextWordIdx];
        if (!/[A-Z`]/.test(nextChar)) {
          continue;
        }
        const prefix = text.slice(start, i);
        if (NOTE_ABBREV_RE.test(prefix)) {
          continue;
        }
        pushSlice(i + 1);
        start = nextWordIdx;
        i = nextWordIdx - 1;
      }
    }

    if (start < text.length) {
      pushSlice(text.length);
    }
    return clauses;
  }

  function forEachInlineBacktickSpan(text, { onPlain, onCode } = {}) {
    const str = String(text ?? "");
    if (!str) {
      return;
    }
    if (
      !str.includes("`") ||
      typeof indexBacktickRuns !== "function" ||
      typeof findNextBacktickRun !== "function"
    ) {
      if (typeof onPlain === "function") {
        onPlain(str);
      }
      return;
    }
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
          if (i > plainStart && typeof onPlain === "function") {
            onPlain(str.slice(plainStart, i));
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
          if (typeof onCode === "function") {
            onCode(codeText, str.slice(i, closePos + tickLen));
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

    if (plainStart < str.length && typeof onPlain === "function") {
      onPlain(str.slice(plainStart));
    }
  }

