  const MAX_MD_BLOCK_DEPTH = 10;
  const MAX_MD_INLINE_DEPTH = 4;
  const MD_CLOSING_PUNCT_RE = /^[.,;:!?)}\]]/;
  const MD_FENCE_OPEN_RE = /^\s{0,3}(\x60{3,})([^\x60]*)$/;
  const MD_FENCE_CLOSE_RE = /^\s{0,3}(\x60{3,})\s*$/;
  const MD_HEADING_RE = /^\s{0,3}(#{1,6})(?:\s+(.*)|\s*)$/;
  const MD_HR_RE = /^\s{0,3}(?:(\*\s*){3,}|(-\s*){3,}|(_\s*){3,})$/;
  const MD_BLOCKQUOTE_RE = /^\s{0,3}> ?(.*)$/;
  const MD_UL_ITEM_RE = /^([ \t]*)([-*+])\s+(.*)$/;
  const MD_OL_ITEM_RE = /^([ \t]*)(\d+)\.\s+(.*)$/;
  const MD_TASK_ITEM_RE = /^\[([ xX])\](?:\s+(.*)|)$/;
  const MD_TABLE_SEP_CELL_RE = /^:?-{1,}:?$/;

  function normalizeMarkdownInput(markdownText) {
    if (markdownText === null || markdownText === undefined) {
      return "";
    }
    return String(markdownText).replace(/\r\n?/g, "\n");
  }

  function measureMarkdownIndent(indentStr) {
    let width = 0;
    for (let i = 0; i < indentStr.length; i += 1) {
      width += indentStr[i] === "\t" ? 2 : 1;
    }
    return width;
  }

  function parseMarkdownListItem(line) {
    const ulMatch = MD_UL_ITEM_RE.exec(line);
    if (ulMatch) {
      return {
        type: "ul",
        indent: measureMarkdownIndent(ulMatch[1]),
        start: 1,
        content: ulMatch[3],
      };
    }
    const olMatch = MD_OL_ITEM_RE.exec(line);
    if (olMatch) {
      const parsedStart = Number.parseInt(olMatch[2], 10);
      return {
        type: "ol",
        indent: measureMarkdownIndent(olMatch[1]),
        start: Number.isFinite(parsedStart) ? parsedStart : 1,
        content: olMatch[3],
      };
    }
    return null;
  }

  function splitMarkdownTableRow(line) {
    let trimmed = line.trim();
    if (trimmed.startsWith("|")) {
      trimmed = trimmed.slice(1);
    }
    if (trimmed.endsWith("|")) {
      let slashCount = 0;
      for (let k = trimmed.length - 2; k >= 0 && trimmed[k] === "\\"; k -= 1) {
        slashCount += 1;
      }
      if (slashCount % 2 === 0) {
        trimmed = trimmed.slice(0, -1);
      }
    }

    const cells = [];
    let current = "";
    let i = 0;
    while (i < trimmed.length) {
      const ch = trimmed[i];
      if (ch === "\\" && i + 1 < trimmed.length && trimmed[i + 1] === "|") {
        current += "|";
        i += 2;
      } else if (ch === "\\" && i + 1 < trimmed.length && trimmed[i + 1] === "\\") {
        let end = i;
        while (end < trimmed.length && trimmed[end] === "\\") {
          end += 1;
        }
        const runLen = end - i;
        if (end < trimmed.length && trimmed[end] === "|") {
          current += "\\".repeat(Math.floor(runLen / 2));
          if (runLen % 2 === 1) {
            current += "|";
            i = end + 1;
          } else {
            i = end;
          }
        } else {
          current += trimmed.slice(i, end);
          i = end;
        }
      } else if (ch === "|") {
        cells.push(current.trim());
        current = "";
        i += 1;
      } else {
        current += ch;
        i += 1;
      }
    }
    cells.push(current.trim());
    return cells;
  }

  function parseMarkdownTableAlignments(separatorLine) {
    if (!separatorLine || !separatorLine.includes("|")) {
      return null;
    }
    const rawCells = splitMarkdownTableRow(separatorLine);
    if (rawCells.length === 0) {
      return null;
    }
    const alignments = [];
    for (const cell of rawCells) {
      if (!MD_TABLE_SEP_CELL_RE.test(cell)) {
        return null;
      }
      const leftColon = cell.startsWith(":");
      const rightColon = cell.endsWith(":");
      if (leftColon && rightColon) {
        alignments.push("center");
      } else if (rightColon) {
        alignments.push("right");
      } else if (leftColon) {
        alignments.push("left");
      } else {
        alignments.push(null);
      }
    }
    return alignments;
  }

  function isMarkdownTableStart(lines, idx) {
    if (idx + 1 >= lines.length) {
      return false;
    }
    const headerLine = lines[idx];
    if (!headerLine || !headerLine.includes("|")) {
      return false;
    }
    return parseMarkdownTableAlignments(lines[idx + 1]) !== null;
  }

  function isMarkdownBlockBoundary(lines, idx) {
    const line = lines[idx];
    if (!line || !line.trim()) {
      return true;
    }
    if (
      MD_FENCE_OPEN_RE.test(line) ||
      MD_HEADING_RE.test(line) ||
      MD_HR_RE.test(line) ||
      MD_BLOCKQUOTE_RE.test(line) ||
      parseMarkdownListItem(line) !== null ||
      isMarkdownTableStart(lines, idx)
    ) {
      return true;
    }
    return false;
  }

  function indexBacktickRuns(text) {
    const runsByLen = new Map();
    let i = 0;
    while (i < text.length) {
      if (text[i] === "`") {
        let end = i + 1;
        while (end < text.length && text[end] === "`") {
          end += 1;
        }
        const len = end - i;
        let list = runsByLen.get(len);
        if (!list) {
          list = [];
          runsByLen.set(len, list);
        }
        list.push(i);
        i = end;
      } else {
        i += 1;
      }
    }
    return runsByLen;
  }

  function findNextBacktickRun(runsByLen, tickLen, minPos) {
    const positions = runsByLen.get(tickLen);
    if (!positions || positions.length === 0) {
      return -1;
    }
    let lo = 0;
    let hi = positions.length - 1;
    let ans = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (positions[mid] >= minPos) {
        ans = positions[mid];
        hi = mid - 1;
      } else {
        lo = mid + 1;
      }
    }
    return ans;
  }

  function findClosingBold(text, searchStart, runsByLen) {
    let pos = searchStart;
    let unmatchedSingleStar = false;

    while (pos < text.length) {
      if (text[pos] === "`") {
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

      if (text[pos] === "*") {
        let runEnd = pos + 1;
        while (runEnd < text.length && text[runEnd] === "*") {
          runEnd += 1;
        }
        const runLen = runEnd - pos;
        if (runLen === 1) {
          const nextChar = pos + 1 < text.length ? text[pos + 1] : "";
          const prevChar = pos > searchStart ? text[pos - 1] : "";
          if (!unmatchedSingleStar && nextChar && !/\s/.test(nextChar) && !MD_CLOSING_PUNCT_RE.test(nextChar)) {
            unmatchedSingleStar = true;
          } else if (unmatchedSingleStar && prevChar && !/\s/.test(prevChar)) {
            unmatchedSingleStar = false;
          }
          pos = runEnd;
          continue;
        }
        if (runLen >= 2 && runLen <= 3 && pos > searchStart && !/\s/.test(text[pos - 1])) {
          if (runLen === 3 && unmatchedSingleStar) {
            return pos + 1;
          }
          return pos;
        }
        pos = runEnd;
        continue;
      }

      pos += 1;
    }

    return -1;
  }

  function findClosingItalic(text, searchStart, runsByLen) {
    let pos = searchStart;
    while (pos < text.length) {
      if (text[pos] === "`") {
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

      if (text[pos] === "*") {
        let runEnd = pos + 1;
        while (runEnd < text.length && text[runEnd] === "*") {
          runEnd += 1;
        }
        const runLen = runEnd - pos;
        if (runLen === 1) {
          if (pos > searchStart && !/\s/.test(text[pos - 1])) {
            return pos;
          }
          pos = runEnd;
          continue;
        }
        if (runLen === 2) {
          const nextChar = runEnd < text.length ? text[runEnd] : "";
          if (nextChar && !/\s/.test(nextChar) && nextChar !== "*") {
            const boldClose = findClosingBold(text, runEnd, runsByLen);
            if (boldClose !== -1) {
              pos = boldClose + 2;
              continue;
            }
          }
        }
        pos = runEnd;
        continue;
      }

      pos += 1;
    }

    return -1;
  }

  function classifyMarkdownLinkUrl(rawUrl) {
    if (typeof rawUrl !== "string") {
      return null;
    }
    if (/[\u0000-\u001F\u007F]/.test(rawUrl)) {
      return null;
    }
    let candidate = rawUrl.trim();
    if (!candidate) {
      return null;
    }
    if (candidate.startsWith("<") && candidate.endsWith(">")) {
      candidate = candidate.slice(1, -1).trim();
      if (!candidate) {
        return null;
      }
    }

    if (/^https?:\/\//i.test(candidate)) {
      if (/\s/.test(candidate)) {
        return null;
      }
      try {
        const parsed = new URL(candidate);
        if (
          (parsed.protocol === "http:" || parsed.protocol === "https:") &&
          Boolean(parsed.hostname)
        ) {
          return { kind: "external", href: parsed.href };
        }
      } catch {
        return null;
      }
      return null;
    }

    if (/^file:\/\//i.test(candidate)) {
      const rawPath = candidate.slice(7);
      if (!rawPath || !rawPath.trim() || /^\/+$/.test(rawPath.trim())) {
        return null;
      }
      let fullPath = rawPath;
      if (fullPath.includes("%")) {
        try {
          const decoded = decodeURIComponent(fullPath);
          if (!/[\u0000-\u001F\u007F]/.test(decoded)) {
            fullPath = decoded;
          }
        } catch {
          fullPath = rawPath;
        }
      }
      return { kind: "file", fullPath };
    }

    return null;
  }

  function formatFileLinkLabel(label) {
    const trimmed = label.trim();
    if (trimmed.length >= 3 && trimmed.startsWith("`") && trimmed.endsWith("`")) {
      const inner = trimmed.slice(1, -1);
      if (!inner.includes("`")) {
        const normalized =
          inner.length >= 2 &&
            inner.startsWith(" ") &&
            inner.endsWith(" ") &&
            inner.trim().length > 0
            ? inner.slice(1, -1)
            : inner;
        if (normalized.trim().length > 0) {
          return normalized;
        }
      }
    }
    return label;
  }

  function indexMarkdownLinkDelimiters(text, runsByLen) {
    const bracketMatches = new Map();
    const parenMatches = new Map();
    const bracketStack = [];
    const parenStack = [];

    let pos = 0;
    while (pos < text.length) {
      const ch = text[pos];
      if (ch === "\n") {
        bracketStack.length = 0;
        parenStack.length = 0;
        pos += 1;
        continue;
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
        bracketStack.push(pos);
      } else if (ch === "]") {
        if (bracketStack.length > 0) {
          bracketMatches.set(bracketStack.pop(), pos);
        }
      } else if (ch === "(") {
        parenStack.push(pos);
      } else if (ch === ")") {
        if (parenStack.length > 0) {
          parenMatches.set(parenStack.pop(), pos);
        }
      }
      pos += 1;
    }

    return { bracketMatches, parenMatches };
  }

