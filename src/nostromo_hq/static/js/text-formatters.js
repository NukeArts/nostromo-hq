  const TICKET_STATUS_LABELS = Object.assign(Object.create(null), {
    open: "Open",
    in_progress: "In Progress",
    in_review: "In Review",
    blocked: "Blocked",
    done: "Done",
  });

  const TICKET_TYPE_LABELS = Object.assign(Object.create(null), {
    feature: "Feature",
    bug: "Bug",
    task: "Task",
  });

  const TIMELINE_KIND_LABELS = Object.assign(Object.create(null), {
    comment: "Comment",
    spec: "Spec",
    design: "Design",
    handoff: "Handoff",
    qa_report: "QA Report",
    ui_grade: "UI Grade",
    status_change: "Status Change",
    git_event: "Git Event",
  });

  const ACTOR_ROLE_LABELS = Object.assign(Object.create(null), {
    boss: "Boss",
    user: "Author",
    dev: "Dev",
    qa: "QA",
    "ui-grader": "UI Grader",
    ui_grader: "UI Grader",
    "ui-designer": "UI Designer",
    ui_designer: "UI Designer",
    system: "System",
  });

  const HUMAN_LABEL_ACRONYMS = new Set(["qa", "ui", "api", "css", "html", "id", "url", "ci", "cd"]);

  function formatHumanEnumLabel(rawValue, canonicalMap, fallback = "—") {
    const raw = rawValue === null || rawValue === undefined ? "" : String(rawValue).trim();
    if (!raw) {
      return fallback;
    }
    const key = raw.toLowerCase();
    if (canonicalMap && canonicalMap[key]) {
      return canonicalMap[key];
    }
    const words = key.split(/[_\-\s]+/).filter(Boolean);
    if (words.length === 0) {
      return fallback;
    }
    return words
      .map((word) =>
        HUMAN_LABEL_ACRONYMS.has(word)
          ? word.toUpperCase()
          : word.charAt(0).toUpperCase() + word.slice(1)
      )
      .join(" ");
  }

  const STATUS_CHANGE_FROM_TO_RE =
    /\b(Status\s+changed\s+from\s+)(`?)([A-Za-z0-9][A-Za-z0-9_-]*)\2(\s+to\s+)(`?)([A-Za-z0-9][A-Za-z0-9_-]*)\5/gi;
  const STATUS_CHANGE_TO_RE =
    /\b(Status\s+changed\s+to\s+)(`?)([A-Za-z0-9][A-Za-z0-9_-]*)\2/gi;

  function formatTicketStatusLabel(status) {
    return formatHumanEnumLabel(status, TICKET_STATUS_LABELS);
  }

  function formatStatusChangeContent(content) {
    if (content === null || content === undefined) {
      return "";
    }
    const raw = String(content);
    if (!raw) {
      return "";
    }
    return raw
      .replace(
        STATUS_CHANGE_FROM_TO_RE,
        (_match, prefix, _fromTick, fromStatus, connector, _toTick, toStatus) =>
          `${prefix}${formatTicketStatusLabel(fromStatus)}${connector}${formatTicketStatusLabel(toStatus)}`
      )
      .replace(
        STATUS_CHANGE_TO_RE,
        (_match, prefix, _toTick, toStatus) => `${prefix}${formatTicketStatusLabel(toStatus)}`
      );
  }

  function formatTicketTypeLabel(type) {
    return formatHumanEnumLabel(type, TICKET_TYPE_LABELS);
  }

  function formatTimelineKindLabel(kind) {
    return formatHumanEnumLabel(kind, TIMELINE_KIND_LABELS, "");
  }

  function formatActorRoleLabel(role) {
    return formatHumanEnumLabel(role, ACTOR_ROLE_LABELS);
  }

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

