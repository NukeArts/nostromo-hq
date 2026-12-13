  function showDarkTooltip(trigger) {
    if (!trigger || typeof trigger.getAttribute !== "function") {
      return;
    }
    const text = String(trigger.getAttribute("data-tooltip") || "").trim();
    if (!text) {
      hideDarkTooltip();
      return;
    }
    if (activeTooltipTrigger && activeTooltipTrigger !== trigger) {
      const prevTrigger = activeTooltipTrigger;
      if (typeof prevTrigger.getAttribute === "function") {
        const prevExisting = String(prevTrigger.getAttribute("aria-describedby") || "").trim();
        if (prevExisting) {
          const remaining = prevExisting
            .split(/\s+/)
            .filter((token) => token && token !== "nostromo-tooltip");
          if (remaining.length > 0) {
            if (typeof prevTrigger.setAttribute === "function") {
              prevTrigger.setAttribute("aria-describedby", remaining.join(" "));
            }
          } else if (typeof prevTrigger.removeAttribute === "function") {
            prevTrigger.removeAttribute("aria-describedby");
          }
        }
      }
    }
    const tip = ensureDarkTooltipElement();
    activeTooltipTrigger = trigger;
    if (typeof trigger.setAttribute === "function") {
      const existing = String(trigger.getAttribute("aria-describedby") || "").trim();
      const tokens = existing ? existing.split(/\s+/).filter(Boolean) : [];
      if (!tokens.includes("nostromo-tooltip")) {
        tokens.push("nostromo-tooltip");
        trigger.setAttribute("aria-describedby", tokens.join(" "));
      }
    }
    const isCompactHint =
      (typeof trigger.getAttribute === "function" &&
        trigger.getAttribute("data-tooltip-compact") === "true") ||
      Boolean(typeof trigger.closest === "function" && trigger.closest("#panel-containers"));
    if (isCompactHint) {
      tip.classList.add("is-compact-hint");
    } else {
      tip.classList.remove("is-compact-hint");
    }
    tip.textContent = text;
    tip.classList.remove("hidden");
    positionDarkTooltip(trigger, tip);
  }

  function findTooltipTrigger(node) {
    let cur = node;
    while (cur && cur.nodeType === 1) {
      if (
        typeof cur.getAttribute === "function" &&
        String(cur.getAttribute("data-tooltip") || "").trim()
      ) {
        return cur;
      }
      cur = cur.parentElement || cur.parentNode;
    }
    return null;
  }

  function setCustomTooltip(node, tooltipText, ariaLabel = null) {
    if (!node) {
      return;
    }
    if (typeof node.removeAttribute === "function") {
      node.removeAttribute("title");
    }
    const cleaned = tooltipText === null || tooltipText === undefined ? "" : String(tooltipText).trim();
    if (cleaned) {
      if (typeof node.setAttribute === "function") {
        node.setAttribute("data-tooltip", cleaned);
      }
    } else if (typeof node.removeAttribute === "function") {
      node.removeAttribute("data-tooltip");
    }
    if (ariaLabel !== null && ariaLabel !== undefined) {
      const cleanedAria = String(ariaLabel).trim();
      if (cleanedAria && typeof node.setAttribute === "function") {
        node.setAttribute("aria-label", cleanedAria);
      }
    }
    if (typeof activeTooltipTrigger !== "undefined" && activeTooltipTrigger === node) {
      if (cleaned) {
        if (
          typeof ensureDarkTooltipElement === "function" &&
          typeof positionDarkTooltip === "function"
        ) {
          const tip = ensureDarkTooltipElement();
          tip.textContent = cleaned;
          tip.classList.remove("hidden");
          positionDarkTooltip(node, tip);
        }
      } else if (typeof hideDarkTooltip === "function") {
        hideDarkTooltip();
      }
    }
  }

  function initDarkTooltipController() {
    if (typeof document.addEventListener !== "function") {
      return;
    }
    document.addEventListener("mouseover", (event) => {
      const trigger = findTooltipTrigger(event && event.target);
      if (trigger) {
        showDarkTooltip(trigger);
      }
    });
    document.addEventListener("mouseout", (event) => {
      if (!activeTooltipTrigger) {
        return;
      }
      const nextTrigger = findTooltipTrigger(event && event.relatedTarget);
      if (nextTrigger && nextTrigger === activeTooltipTrigger) {
        return;
      }
      if (nextTrigger) {
        showDarkTooltip(nextTrigger);
      } else {
        hideDarkTooltip();
      }
    });
    document.addEventListener("focusin", (event) => {
      const trigger = findTooltipTrigger(event && event.target);
      if (!trigger) {
        hideDarkTooltip();
        return;
      }
      if (typeof trigger.matches === "function") {
        let isFocusVisible = true;
        try {
          isFocusVisible = trigger.matches(":focus-visible");
        } catch {
          isFocusVisible = true;
        }
        if (!isFocusVisible) {
          hideDarkTooltip();
          return;
        }
      }
      showDarkTooltip(trigger);
    });
    document.addEventListener("focusout", (event) => {
      const nextTrigger = findTooltipTrigger(event && event.relatedTarget);
      if (nextTrigger && nextTrigger === activeTooltipTrigger) {
        return;
      }
      hideDarkTooltip();
    });
    document.addEventListener("pointerdown", hideDarkTooltip, true);
    if (typeof window.addEventListener === "function") {
      window.addEventListener("scroll", hideDarkTooltip, true);
      window.addEventListener("resize", () => {
        hideDarkTooltip();
        if (state.activeTab === "boss" && typeof scheduleWorkflowBounceAlignment === "function") {
          const graphEl = els.bossWorkflowGraph || document.getElementById("boss-workflow-graph");
          scheduleWorkflowBounceAlignment(graphEl);
        }
      });
    }
  }

  function clearNode(node) {
    if (activeTooltipTrigger && activeTooltipTrigger !== node) {
      let cur = activeTooltipTrigger.parentNode || null;
      while (cur) {
        if (cur === node) {
          hideDarkTooltip();
          break;
        }
        cur = cur.parentNode || null;
      }
    }
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
    if (activeTooltipTrigger && activeTooltipTrigger.isConnected === false) {
      hideDarkTooltip();
    }
  }

  function replaceNodeChildren(node, ...items) {
    if (!node) {
      return;
    }
    const hadTooltipInside = (() => {
      if (!activeTooltipTrigger || activeTooltipTrigger === node) {
        return false;
      }
      let cur = activeTooltipTrigger.parentNode || null;
      while (cur) {
        if (cur === node) {
          return true;
        }
        cur = cur.parentNode || null;
      }
      return false;
    })();
    if (typeof node.replaceChildren === "function") {
      node.replaceChildren(...items);
    } else {
      clearNode(node);
      for (const item of items) {
        if (item === null || item === undefined) {
          continue;
        }
        const tag = typeof item.tagName === "string" ? item.tagName.toUpperCase() : "";
        if (
          (item.nodeType === 11 || tag === "FRAGMENT" || tag === "#FRAGMENT" || tag === "#FRAG") &&
          Array.isArray(item.children)
        ) {
          for (const kid of item.children.slice()) {
            node.appendChild(kid);
          }
        } else {
          node.appendChild(item);
        }
      }
    }
    if (
      hadTooltipInside &&
      activeTooltipTrigger &&
      (activeTooltipTrigger.isConnected === false ||
        (typeof node.contains === "function" && !node.contains(activeTooltipTrigger)))
    ) {
      hideDarkTooltip();
    } else if (activeTooltipTrigger && activeTooltipTrigger.isConnected === false) {
      hideDarkTooltip();
    }
  }

  const SCROLL_CONTAINER_SELECTORS =
    ".artifact-preview, #boss-ticket-list, #boss-dialogue-viewport, #boss-dialogue-thread, #boss-dialogue-modal-body, #boss-crew-log-tail, #boss-workflow-graph, .workflow-graph-rail, .containers-viewport, .table-scroll, .table-wrap, .workloads-list";

  function getWindowScrollX() {
    if (typeof window.scrollX === "number" && Number.isFinite(window.scrollX)) {
      return Math.max(0, window.scrollX);
    }
    if (typeof window.pageXOffset === "number" && Number.isFinite(window.pageXOffset)) {
      return Math.max(0, window.pageXOffset);
    }
    return 0;
  }

  function resolveScrollContainerKey(node, index) {
    if (!node) {
      return `idx:${index}`;
    }
    if (node.id) {
      if (
        (node.id === "boss-dialogue-viewport" ||
          node.id === "boss-dialogue-thread" ||
          node.id === "boss-dialogue-modal-body") &&
        typeof node.getAttribute === "function"
      ) {
        const tid = node.getAttribute("data-rendered-ticket-id") || "";
        return `id:${node.id}:${tid}`;
      }
      if (node.id === "boss-crew-log-tail" && typeof node.getAttribute === "function") {
        const tid = node.getAttribute("data-log-ticket-id") || "";
        return `id:${node.id}:${tid}`;
      }
      if (node.id === "boss-workflow-graph" && typeof node.getAttribute === "function") {
        const tid = node.getAttribute("data-rendered-ticket-id") || "";
        return `id:${node.id}:${tid}`;
      }
      return `id:${node.id}`;
    }
    if (node.classList && node.classList.contains("workflow-graph-rail")) {
      const tid =
        typeof node.getAttribute === "function"
          ? node.getAttribute("data-rendered-ticket-id") || ""
          : "";
      return `workflow-rail:${tid}`;
    }
    const cls = typeof node.className === "string" ? node.className : "";
    let scopeId = "";
    if (typeof node.closest === "function") {
      const hostPanel = node.closest("[id]");
      if (hostPanel && hostPanel.id) {
        scopeId = hostPanel.id;
      }
    }
    if (node.classList && node.classList.contains("artifact-preview")) {
      const proj =
        typeof node.getAttribute === "function"
          ? node.getAttribute("data-artifact-project") || ""
          : "";
      const mode =
        typeof node.getAttribute === "function"
          ? node.getAttribute("data-preview-mode") || ""
          : "";
      return `preview:${scopeId}:${proj}:${mode}`;
    }
    return `cls:${scopeId}:${cls.split(/\s+/)[0] || "node"}:${index}`;
  }

  function snapshotScrollPositions(root = document) {
    const windowX = getWindowScrollX();
    const windowY = typeof getWindowScrollY === "function" ? getWindowScrollY() : 0;
    const containers = new Map();
    if (root && typeof root.querySelectorAll === "function") {
      const nodes = Array.from(root.querySelectorAll(SCROLL_CONTAINER_SELECTORS));
      nodes.forEach((node, idx) => {
        if (!node) {
          return;
        }
        const scrollTop =
          typeof node.scrollTop === "number" && Number.isFinite(node.scrollTop)
            ? node.scrollTop
            : 0;
        const scrollLeft =
          typeof node.scrollLeft === "number" && Number.isFinite(node.scrollLeft)
            ? node.scrollLeft
            : 0;
        if (scrollTop > 0 || scrollLeft > 0) {
          const key = resolveScrollContainerKey(node, idx);
          containers.set(key, { node, scrollTop, scrollLeft });
        }
      });
    }
    return { windowX, windowY, containers };
  }

  function restoreScrollPositions(snapshot, root = document) {
    if (!snapshot) {
      return;
    }
    if (
      snapshot.containers &&
      snapshot.containers.size > 0 &&
      root &&
      typeof root.querySelectorAll === "function"
    ) {
      const nodes = Array.from(root.querySelectorAll(SCROLL_CONTAINER_SELECTORS));
      nodes.forEach((node, idx) => {
        if (!node) {
          return;
        }
        if (
          (node.id === "boss-crew-log-tail" ||
            node.id === "boss-dialogue-viewport" ||
            node.id === "boss-dialogue-thread" ||
            node.id === "boss-dialogue-modal-body") &&
          node.dataset &&
          node.dataset.scrollAutoFollowed === "1"
        ) {
          delete node.dataset.scrollAutoFollowed;
          return;
        }
        const key = resolveScrollContainerKey(node, idx);
        const saved = snapshot.containers.get(key);
        if (!saved) {
          return;
        }
        if (saved.scrollTop > 0 && node.scrollTop !== saved.scrollTop) {
          node.scrollTop = saved.scrollTop;
        }
        if (saved.scrollLeft > 0 && node.scrollLeft !== saved.scrollLeft) {
          node.scrollLeft = saved.scrollLeft;
        }
      });
    }
    if (typeof window.scrollTo === "function") {
      const currentX = getWindowScrollX();
      const currentY = typeof getWindowScrollY === "function" ? getWindowScrollY() : 0;
      if (
        Math.abs(currentX - snapshot.windowX) > 0 ||
        Math.abs(currentY - snapshot.windowY) > 0
      ) {
        window.scrollTo(snapshot.windowX, snapshot.windowY);
      }
    }
  }

  function buildArtifactPreviewFingerprint(artifact, mode) {
    if (!artifact) {
      return "empty";
    }
    const normalizedMode = mode === "raw" ? "raw" : "rendered";
    return [
      artifact.project || "",
      normalizedMode,
      artifact.updated_at || "",
      artifact.error || "",
      artifact.truncated ? "1" : "0",
      artifact.relative_path || "",
      artifact.line_count ?? "",
      artifact.size_bytes ?? "",
      artifact.preview || "",
    ].join("\u0000");
  }

  function buildBossDialogueThreadFingerprint(
    detail,
    mode,
    threadExpanded,
    visibleCount,
    shownEntries,
    startIdx
  ) {
    if (!detail) {
      return "none";
    }
    const parts = [
      String(detail.id),
      detail.project || "",
      mode || "chat",
      threadExpanded ? "1" : "0",
      String(visibleCount),
    ];
    for (let i = 0; i < shownEntries.length; i += 1) {
      const entry = shownEntries[i];
      const origIdx = startIdx + i;
      parts.push(
        String(entry.id ?? origIdx),
        String(entry.role || ""),
        String(entry.kind || ""),
        String(entry.artifact_path || ""),
        String(entry.created_at || ""),
        String(entry.content ?? "")
      );
    }
    return parts.join("\u0000");
  }

  function shortHash(value) {
    const str = String(value || "");
    let hash = 2166136261;
    for (let i = 0; i < str.length; i += 1) {
      hash ^= str.charCodeAt(i);
      hash = Math.imul(hash, 16777619);
    }
    return (hash >>> 0).toString(36);
  }

  function setNoteExpanded(key, expanded) {
    if (!key) {
      return;
    }
    if (expanded) {
      if (!state.expandedNotes.has(key) && state.expandedNotes.size >= MAX_EXPANDED_NOTES) {
        const oldestKey = state.expandedNotes.values().next().value;
        if (oldestKey !== undefined) {
          state.expandedNotes.delete(oldestKey);
        }
      }
      state.expandedNotes.add(key);
    } else {
      state.expandedNotes.delete(key);
    }
  }

  function normalizeClampText(rawText) {
    if (rawText === null || rawText === undefined) {
      return "";
    }
    return String(rawText).replace(/\r\n?/g, "\n").trim();
  }

  function shouldClampText(rawText, maxChars, maxLines) {
    const normalized = normalizeClampText(rawText);
    if (!normalized) {
      return false;
    }
    const lineCount = normalized.split("\n").length;
    return normalized.length > maxChars || lineCount > maxLines;
  }

  function buildRunSignature(run) {
    if (!run || typeof run !== "object") {
      return "|||||";
    }
    const crew = typeof run.crew === "string" ? run.crew.trim() : "";
    return `${run.ts || ""}|${run.project || ""}|${run.role || ""}|${crew}|${run.status || ""}|${shortHash(run.notes || "")}`;
  }

  function buildRunNoteKey(scope, run, dupIdx) {
    return `${scope}|${buildRunSignature(run)}#${dupIdx}`;
  }

  function nextDuplicateIndex(seenMap, signature) {
    const count = seenMap.get(signature) || 0;
    seenMap.set(signature, count + 1);
    return count;
  }

  function isSameRun(a, b) {
    if (!a || !b || typeof a !== "object" || typeof b !== "object") {
      return false;
    }
    return (
      (a.ts || "") === (b.ts || "") &&
      (a.project || "") === (b.project || "") &&
      (a.role || "") === (b.role || "") &&
      (a.status || "") === (b.status || "") &&
      String(a.notes || "") === String(b.notes || "")
    );
  }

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

