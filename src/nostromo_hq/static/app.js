(() => {
  "use strict";

  const AGENT_ROLES = ["boss", "dev", "qa", "ui-grader"];
  const VALID_TABS = new Set(["overview", ...AGENT_ROLES]);
  const DEFAULT_OVERVIEW_TELEMETRY_LIMIT = 8;
  const DEFAULT_AGENT_RUNS_LIMIT = 5;
  const DEFAULT_OVERVIEW_WORKLOADS_LIMIT = 4;
  const DEFAULT_AGENT_WORKLOADS_LIMIT = 3;
  const DEFAULT_BOSS_TICKETS_LIMIT = 8;
  const DEFAULT_BOSS_DIALOGUE_LIMIT = 5;
  const MAX_EXPANDED_NOTES = 200;
  const NOTE_CLAMP_2_CHARS = 140;
  const NOTE_CLAMP_2_LINES = 2;
  const DESC_CLAMP_3_CHARS = 220;
  const DESC_CLAMP_3_LINES = 3;
  const MSG_CLAMP_4_CHARS = 280;
  const MSG_CLAMP_4_LINES = 4;

  let clampDomSeq = 0;

  const state = {
    refreshTimerId: null,
    isRefreshing: false,
    intervalSeconds: 15,
    lastActiveIntervalSeconds: 15,
    autoRefreshEnabled: true,
    activeTab: "overview",
    selectedArtifactProject: {},
    artifactPreviewMode: {},
    agentActiveView: Object.create(null),
    latestTelemetry: null,
    latestWorkloads: null,
    latestAgents: null,
    latestTickets: null,
    latestCrew: null,
    expandedNotes: new Set(),
    overviewTelemetryExpanded: false,
    agentRunsExpanded: Object.create(null),
    workloadsExpanded: Object.create(null),
    workspaceBoardExpanded: Object.create(null),
    artifactScreenshotsExpanded: Object.create(null),
    bossTicketsExpanded: false,
    bossAgentCoreExpanded: false,
    bossCrewLogExpanded: Object.create(null),
    bossThreadExpanded: Object.create(null),
    bossCrewNotices: Object.create(null),
    bossTicketRequestSeq: 0,
    bossComposerMode: "write",
    bossTicketStatusFilter: "",
    selectedBossTicketId: null,
    selectedBossTicketDetail: null,
    bossDialogueMode: "chat",
    filters: {
      project: "",
      role: "",
      status: "",
    },
  };

  const els = {
    overallHealthBadge: document.getElementById("overall-health-badge"),
    lastUpdated: document.getElementById("last-updated"),
    liveRefreshPill: document.getElementById("live-refresh-pill"),
    liveRefreshToggle: document.getElementById("live-refresh-toggle"),
    liveRefreshLabel: document.getElementById("live-refresh-label"),
    refreshInterval: document.getElementById("refresh-interval"),
    refreshBtn: document.getElementById("refresh-btn"),
    globalErrorBanner: document.getElementById("global-error-banner"),

    tabButtons: Array.from(document.querySelectorAll(".tab-btn[data-tab]")),
    tabPanels: {
      overview: document.getElementById("panel-tab-overview"),
      boss: document.getElementById("panel-tab-boss"),
      dev: document.getElementById("panel-tab-dev"),
      qa: document.getElementById("panel-tab-qa"),
      "ui-grader": document.getElementById("panel-tab-ui-grader"),
    },
    agentContainers: {
      boss: document.getElementById("boss-agent-core"),
      dev: document.getElementById("panel-tab-dev"),
      qa: document.getElementById("panel-tab-qa"),
      "ui-grader": document.getElementById("panel-tab-ui-grader"),
    },
    tabStatusBadges: {
      boss: document.getElementById("tab-status-boss"),
      dev: document.getElementById("tab-status-dev"),
      qa: document.getElementById("tab-status-qa"),
      "ui-grader": document.getElementById("tab-status-ui-grader"),
    },

    bossTicketsSummary: document.getElementById("boss-tickets-summary"),
    bossTicketsStatusBadge: document.getElementById("boss-tickets-status-badge"),
    bossTicketsNotice: document.getElementById("boss-tickets-notice"),
    bossTicketsStatusBar: document.getElementById("boss-tickets-status-bar"),
    bossTicketList: document.getElementById("boss-ticket-list"),
    bossTicketListDisclosure: document.getElementById("boss-ticket-list-disclosure"),
    bossDialogueEmpty: document.getElementById("boss-dialogue-empty"),
    bossDialogueDetail: document.getElementById("boss-dialogue-detail"),
    bossTicketKey: document.getElementById("boss-ticket-key"),
    bossTicketProject: document.getElementById("boss-ticket-project"),
    bossTicketType: document.getElementById("boss-ticket-type"),
    bossTicketStatus: document.getElementById("boss-ticket-status"),
    bossTicketTitle: document.getElementById("boss-ticket-title"),
    bossTicketBranchRow: document.getElementById("boss-ticket-branch-row"),
    bossStartCrewBtn: document.getElementById("boss-start-crew-btn"),
    bossCrewSkipUi: document.getElementById("boss-crew-skip-ui"),
    bossCrewStatusBadge: document.getElementById("boss-crew-status-badge"),
    bossCrewStepper: document.getElementById("boss-crew-stepper"),
    bossCrewStepperList: document.getElementById("boss-crew-stepper-list"),
    bossCrewFriction: document.getElementById("boss-crew-friction"),
    bossCrewFrictionLabel: document.getElementById("boss-crew-friction-label"),
    bossCrewFrictionText: document.getElementById("boss-crew-friction-text"),
    bossCrewNotice: document.getElementById("boss-crew-notice"),
    bossCrewLogBox: document.getElementById("boss-crew-log-box"),
    bossCrewLogDetails: document.getElementById("boss-crew-log-details"),
    bossCrewLogMeta: document.getElementById("boss-crew-log-meta"),
    bossCrewLogTail: document.getElementById("boss-crew-log-tail"),
    bossTicketDescription: document.getElementById("boss-ticket-description"),
    bossTicketDescriptionActions: document.getElementById("boss-ticket-description-actions"),
    bossDialogueModeChat: document.getElementById("boss-dialogue-mode-chat"),
    bossDialogueModeAll: document.getElementById("boss-dialogue-mode-all"),
    bossDialogueHeading: document.getElementById("boss-dialogue-heading"),
    bossDialogueCount: document.getElementById("boss-dialogue-count"),
    bossDialogueDisclosureBar: document.getElementById("boss-dialogue-disclosure-bar"),
    bossDialogueThread: document.getElementById("boss-dialogue-thread"),
    bossDialogueError: document.getElementById("boss-dialogue-error"),
    bossDialogueForm: document.getElementById("boss-dialogue-form"),
    bossDialogueRole: document.getElementById("boss-dialogue-role"),
    bossAskReasoningBtn: document.getElementById("boss-ask-reasoning-btn"),
    bossDialogueModeWrite: document.getElementById("boss-dialogue-mode-write"),
    bossDialogueModePreview: document.getElementById("boss-dialogue-mode-preview"),
    bossDialogueInput: document.getElementById("boss-dialogue-input"),
    bossDialoguePreview: document.getElementById("boss-dialogue-preview"),
    bossDialogueSubmitBtn: document.getElementById("boss-dialogue-submit-btn"),
    bossAgentDetails: document.getElementById("boss-agent-details"),
    bossAgentDetailsMeta: document.getElementById("boss-agent-details-meta"),

    metricsSource: document.getElementById("metrics-source"),
    metricsStatusBadge: document.getElementById("metrics-status-badge"),
    metricsNotice: document.getElementById("metrics-notice"),
    metricsBody: document.getElementById("metrics-body"),

    workspacesSummary: document.getElementById("workspaces-summary"),
    workspacesStatusBadge: document.getElementById("workspaces-status-badge"),
    workspacesNotice: document.getElementById("workspaces-notice"),
    workspacesBody: document.getElementById("workspaces-body"),

    telemetrySummary: document.getElementById("telemetry-summary"),
    telemetryStatusBadge: document.getElementById("telemetry-status-badge"),
    telemetryNotice: document.getElementById("telemetry-notice"),
    kpiTotalRuns: document.getElementById("kpi-total-runs"),
    kpiOkPass: document.getElementById("kpi-ok-pass"),
    kpiOkPassDetail: document.getElementById("kpi-ok-pass-detail"),
    kpiFailRuns: document.getElementById("kpi-fail-runs"),
    kpiPassRate: document.getElementById("kpi-pass-rate"),
    kpiSuccessRate: document.getElementById("kpi-success-rate"),
    filterProject: document.getElementById("filter-project"),
    filterRole: document.getElementById("filter-role"),
    filterStatus: document.getElementById("filter-status"),
    filterResetBtn: document.getElementById("filter-reset-btn"),
    telemetryTableBody: document.getElementById("telemetry-table-body"),
    telemetryDisclosureBar: document.getElementById("telemetry-disclosure-bar"),

    workloadsPanel: document.querySelector(".panel-workloads"),
    workloadsUser: document.getElementById("workloads-user"),
    workloadsStatusBadge: document.getElementById("workloads-status-badge"),
    workloadsNotice: document.getElementById("workloads-notice"),
    countPytest: document.getElementById("count-pytest"),
    countChromium: document.getElementById("count-chromium"),
    countPodman: document.getElementById("count-podman"),
    workloadsList: document.getElementById("workloads-list"),

    footerGitCommit: document.getElementById("footer-git-commit"),
    footerHostUptime: document.getElementById("footer-host-uptime"),
  };

  function el(tag, className, textContent) {
    const node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (textContent !== undefined && textContent !== null) {
      node.textContent = String(textContent);
    }
    return node;
  }

  function clearNode(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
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
      return "||||";
    }
    return `${run.ts || ""}|${run.project || ""}|${run.role || ""}|${run.status || ""}|${shortHash(run.notes || "")}`;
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
    /\bTKT-\d+\b|(?<![=./_-])\b\d+\/\d+[ \t]+(?:pytest(?:[ \t]+tests?)?(?:[ \t]+(?:pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?))?|tests?(?:[ \t]+(?:pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?))?|pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?)\b|(?<![=./_-])\b\d+[ \t]+(?:pytest[ \t]+tests?(?:[ \t]+(?:pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?))?|pytest[ \t]+(?:fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?)|tests(?:[ \t]+(?:pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?))?|test[ \t]+(?:pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?))\b|(?<![#/_-])\b(?=[0-9a-f]{7}\b)(?=[0-9a-f]{0,6}[0-9])(?=[0-9a-f]{0,6}[a-f])[0-9a-f]{7}\b/g;
  const RUN_NOTE_TICKET_RE = /^TKT-\d+$/;
  const RUN_NOTE_SHA_RE = /^(?=[0-9a-f]{7}$)(?=[0-9a-f]{0,6}[0-9])(?=[0-9a-f]{0,6}[a-f])[0-9a-f]{7}$/;
  const RUN_NOTE_RATIO_PREFIX_RE = /^(\d+)\/(\d+)[ \t]+/;
  const RUN_NOTE_COUNT_PREFIX_RE = /^(\d+)[ \t]+/;
  const RUN_NOTE_NON_PASS_RE = /\b(?:fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?)\b/i;

  function classifyRunNoteToken(token) {
    if (!token) {
      return "";
    }
    if (RUN_NOTE_TICKET_RE.test(token)) {
      return "note-token note-token-ticket";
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

  function appendRunNoteTokens(fragment, segment) {
    if (!segment) {
      return;
    }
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
      if (tokenClass) {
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

  function renderRunNoteTokens(text) {
    const fragment = document.createDocumentFragment();
    if (text === null || text === undefined || text === "") {
      return fragment;
    }
    appendRunNoteTokens(fragment, String(text));
    return fragment;
  }

  function appendTechnicalTokenChips(fragment, plainSegment) {
    if (!plainSegment) {
      return;
    }
    NOTE_TECH_TOKEN_RE.lastIndex = 0;
    let lastIdx = 0;
    let match = NOTE_TECH_TOKEN_RE.exec(plainSegment);
    while (match !== null) {
      const startIdx = match.index;
      const rawMatch = match[0];
      if (startIdx > lastIdx) {
        appendRunNoteTokens(fragment, plainSegment.slice(lastIdx, startIdx));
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
      appendRunNoteTokens(fragment, plainSegment.slice(lastIdx));
    }
  }

  function renderStructuredInlineTokens(text) {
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
            appendTechnicalTokenChips(fragment, text.slice(plainStart, i));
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
      appendTechnicalTokenChips(fragment, text.slice(plainStart));
    }
    return fragment;
  }

  function populateStructuredTelemetryNote(container, normalizedText) {
    clearNode(container);
    container.classList.remove("md-prose");
    if (hasMultilineMarkdownStructure(normalizedText)) {
      container.classList.add("md-prose");
      container.appendChild(renderMarkdownToFragment(normalizedText, ""));
      return;
    }
    const { lead, bullets } = parseTelemetryNoteClauses(normalizedText);
    const leadEl = el("p", "note-structured-lead");
    leadEl.appendChild(renderStructuredInlineTokens(lead));
    container.appendChild(leadEl);

    if (bullets.length > 0) {
      const listEl = el("ul", "note-structured-list");
      for (const bullet of bullets) {
        const li = el("li");
        li.appendChild(renderStructuredInlineTokens(bullet));
        listEl.appendChild(li);
      }
      container.appendChild(listEl);
    }
  }

  function createClampableNote({
    text,
    fallback = "—",
    clampLines = NOTE_CLAMP_2_LINES,
    maxChars = NOTE_CLAMP_2_CHARS,
    key = "",
    textClass = "note-text",
    noteIdPrefix = "note",
  }) {
    const normalized = normalizeClampText(text);
    const wrap = el("div", "clampable-block");
    if (!normalized) {
      wrap.appendChild(el("p", `${textClass} is-fallback`, fallback));
      return wrap;
    }

    const needsClamp = shouldClampText(normalized, maxChars, clampLines);
    if (needsClamp) {
      const clampClass = `is-clamped-${clampLines}`;
      const isExpanded = Boolean(key && state.expandedNotes.has(key));
      clampDomSeq += 1;
      const noteId = `${noteIdPrefix}-${shortHash(key || normalized)}-${clampDomSeq}`;

      const contentRegion = el("div", "note-content-region");
      contentRegion.id = noteId;

      const textEl = el(
        "p",
        isExpanded ? `${textClass} hidden` : `${textClass} ${clampClass}`
      );
      textEl.appendChild(renderRunNoteTokens(normalized));
      const structuredEl = el("div", isExpanded ? "note-structured" : "note-structured hidden");
      let structuredBuilt = false;
      const ensureStructuredBuilt = () => {
        if (!structuredBuilt) {
          populateStructuredTelemetryNote(structuredEl, normalized);
          structuredBuilt = true;
        }
      };
      if (isExpanded) {
        ensureStructuredBuilt();
      }

      contentRegion.appendChild(textEl);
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
        textEl.classList.toggle("hidden", nextExpanded);
        if (nextExpanded) {
          ensureStructuredBuilt();
        }
        structuredEl.classList.toggle("hidden", !nextExpanded);
        toggleBtn.textContent = nextExpanded ? "Show less" : "Show more";
        toggleBtn.setAttribute("aria-expanded", String(nextExpanded));
      });
      wrap.appendChild(toggleBtn);
    } else {
      const textEl = el("p", textClass);
      textEl.appendChild(renderRunNoteTokens(normalized));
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
    bodyEl.classList.remove(
      "md-clamped-desc",
      "md-clamped-msg",
      "is-clamped-2",
      "is-clamped-3",
      "is-clamped-4"
    );
    bodyEl.classList.add("md-prose");
    clearNode(bodyEl);
    if (toggleContainer) {
      clearNode(toggleContainer);
    }

    const normalized = normalizeClampText(text);
    if (!normalized) {
      bodyEl.appendChild(el("p", "md-empty", fallback));
      return;
    }

    bodyEl.appendChild(renderMarkdownToFragment(normalized, fallback));
    const needsClamp = shouldClampMarkdown(normalized, maxChars, maxLines);
    if (!needsClamp) {
      return;
    }

    const isExpanded = Boolean(key && state.expandedNotes.has(key));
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
      });
      toggleContainer.appendChild(toggleBtn);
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
  }) {
    const normalized = normalizeClampText(text);
    const wrap = el("div", "clampable-block");
    const bodyEl = el("div", `${bodyClass} md-prose`);
    wrap.appendChild(bodyEl);

    if (!normalized) {
      bodyEl.appendChild(el("p", "md-empty", fallback));
      return wrap;
    }

    bodyEl.appendChild(renderMarkdownToFragment(normalized, fallback));
    const needsClamp = shouldClampMarkdown(normalized, maxChars, maxLines);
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

  function setNotice(node, message, isDanger = false) {
    if (!message) {
      node.textContent = "";
      node.className = "alert-banner hidden";
      return;
    }
    node.textContent = message;
    node.className = isDanger ? "alert-banner alert-danger" : "alert-banner";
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
        els.footerHostUptime.setAttribute("title", `Source: ${uptimeSource}`);
      } else {
        els.footerHostUptime.removeAttribute("title");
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

  function createProgressBar(percent, label) {
    const clamped = Math.max(0, Math.min(100, Number(percent) || 0));
    const track = el("div", "progress-track");
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-label", label);
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", "100");
    track.setAttribute("aria-valuenow", String(Math.round(clamped)));

    const fill = el("div", `progress-fill ${progressLevel(clamped)}`.trim());
    fill.style.width = `${clamped}%`;
    track.appendChild(fill);
    return track;
  }

  function createDetailRow(label, value) {
    const row = el("div", "metric-detail-row");
    row.appendChild(el("span", "", label));
    row.appendChild(el("span", "mono", value));
    return row;
  }

  function renderMetrics(metrics) {
    const statusInfo = collectorStatusMeta(metrics.status);
    setBadge(els.metricsStatusBadge, statusInfo.label, statusInfo.variant);
    els.metricsSource.textContent = metrics.source ? "host-pulse" : "host-pulse (unavailable)";
    setNotice(els.metricsNotice, metrics.error, metrics.status === "unavailable");

    clearNode(els.metricsBody);

    if (!metrics.cpu || !metrics.memory || !metrics.disk || !metrics.cgroup) {
      const empty = el("div", "empty-state");
      empty.appendChild(el("span", "badge badge-danger", "Unavailable"));
      empty.appendChild(
        el("span", "empty-state-title", "Host & cgroup metrics could not be collected.")
      );
      els.metricsBody.appendChild(empty);
      return;
    }

    const grid = el("div", "metrics-grid");

    // CPU Card
    const cpuCard = el("article", "metric-card");
    const cpuHeader = el("div", "metric-card-header");
    cpuHeader.appendChild(el("h3", "metric-card-title", "CPU Load (1m / 5m / 15m)"));
    cpuHeader.appendChild(el("span", "badge badge-info", `${metrics.cpu.cpu_count} cores`));
    cpuCard.appendChild(cpuHeader);
    cpuCard.appendChild(
      el(
        "div",
        "metric-primary mono",
        `${metrics.cpu.load_1m.toFixed(2)} / ${metrics.cpu.load_5m.toFixed(2)} / ${metrics.cpu.load_15m.toFixed(2)}`
      )
    );
    const cpuDetails = el("div", "metric-detail-list");
    cpuDetails.appendChild(
      createDetailRow(
        "Tasks (running / total)",
        `${metrics.cpu.running_tasks} / ${metrics.cpu.total_tasks}`
      )
    );
    cpuCard.appendChild(cpuDetails);
    grid.appendChild(cpuCard);

    // Memory Card
    const memCard = el("article", "metric-card");
    const memHeader = el("div", "metric-card-header");
    memHeader.appendChild(el("h3", "metric-card-title", "Host Memory"));
    memHeader.appendChild(
      el("span", "badge badge-info", formatPercent(metrics.memory.used_percent))
    );
    memCard.appendChild(memHeader);
    memCard.appendChild(
      el(
        "div",
        "metric-primary mono",
        `${formatBytes(metrics.memory.used_bytes)} / ${formatBytes(metrics.memory.total_bytes)}`
      )
    );
    memCard.appendChild(createProgressBar(metrics.memory.used_percent, "Host memory used percent"));
    const memDetails = el("div", "metric-detail-list");
    memDetails.appendChild(
      createDetailRow("Available", formatBytes(metrics.memory.available_bytes))
    );
    memDetails.appendChild(createDetailRow("Free", formatBytes(metrics.memory.free_bytes)));
    memCard.appendChild(memDetails);
    grid.appendChild(memCard);

    // Disk Card
    const diskCard = el("article", "metric-card");
    const diskHeader = el("div", "metric-card-header");
    diskHeader.appendChild(el("h3", "metric-card-title", `Disk (${metrics.disk.mount})`));
    diskHeader.appendChild(
      el("span", "badge badge-info", formatPercent(metrics.disk.used_percent))
    );
    diskCard.appendChild(diskHeader);
    diskCard.appendChild(
      el(
        "div",
        "metric-primary mono",
        `${formatBytes(metrics.disk.used_bytes)} / ${formatBytes(metrics.disk.total_bytes)}`
      )
    );
    diskCard.appendChild(createProgressBar(metrics.disk.used_percent, "Root disk used percent"));
    const diskDetails = el("div", "metric-detail-list");
    diskDetails.appendChild(createDetailRow("Free", formatBytes(metrics.disk.free_bytes)));
    diskCard.appendChild(diskDetails);
    grid.appendChild(diskCard);

    // Cgroup Card
    const cg = metrics.cgroup;
    const cgCard = el("article", "metric-card");
    const cgHeader = el("div", "metric-card-header");
    const cgTitle = el("h3", "metric-card-title", "Cgroup v2 Limits");
    if (cg.path) {
      cgTitle.title = `Cgroup path: ${cg.path}`;
    }
    cgHeader.appendChild(cgTitle);
    cgHeader.appendChild(
      el(
        "span",
        `badge ${cg.available ? "badge-ok" : "badge-warn"}`,
        cg.available ? "Active" : "Unavailable"
      )
    );
    cgCard.appendChild(cgHeader);

    if (cg.available) {
      const memMaxText = cg.memory_max_bytes !== null ? formatBytes(cg.memory_max_bytes) : "Unlimited";
      cgCard.appendChild(
        el("div", "metric-primary mono", `${formatBytes(cg.memory_current_bytes)} / ${memMaxText}`)
      );
      if (cg.memory_used_percent !== null) {
        cgCard.appendChild(createProgressBar(cg.memory_used_percent, "Cgroup memory used percent"));
      }
      const cgDetails = el("div", "metric-detail-list");
      cgDetails.appendChild(
        createDetailRow(
          "Memory Used / High",
          `${formatPercent(cg.memory_used_percent)} / ${cg.memory_high_bytes !== null ? formatBytes(cg.memory_high_bytes) : "Unlimited"}`
        )
      );
      cgDetails.appendChild(
        createDetailRow(
          "CPU Quota / PIDs",
          `${cg.cpu_max_cores !== null ? `${cg.cpu_max_cores.toFixed(1)}c` : "Unlim"} · ${cg.pids_current ?? "N/A"}/${cg.pids_max ?? "Unlim"}`
        )
      );
      cgCard.appendChild(cgDetails);
    } else {
      cgCard.appendChild(
        el("div", "metric-detail-list", "Cgroup v2 limits are not available on this host.")
      );
    }
    grid.appendChild(cgCard);

    els.metricsBody.appendChild(grid);
  }

  function renderWorkspaces(workspaces) {
    const statusInfo = collectorStatusMeta(workspaces.status);
    setBadge(els.workspacesStatusBadge, statusInfo.label, statusInfo.variant);
    els.workspacesSummary.textContent = `${workspaces.total_projects} projects · ${workspaces.dirty_projects} dirty`;
    setNotice(els.workspacesNotice, workspaces.error, workspaces.status === "unavailable");

    clearNode(els.workspacesBody);

    if (!workspaces.projects || workspaces.projects.length === 0) {
      const empty = el("div", "empty-state");
      empty.appendChild(el("span", "badge badge-neutral", "Empty"));
      empty.appendChild(
        el("span", "empty-state-title", "No workspace project directories found.")
      );
      els.workspacesBody.appendChild(empty);
      return;
    }

    const list = el("div", "workspace-list");
    for (const project of workspaces.projects) {
      const card = el("article", "workspace-card");

      const top = el("div", "workspace-top");
      top.appendChild(el("div", "workspace-name mono", project.name));

      const badges = el("div", "workspace-badges");
      if (project.is_git_repo) {
        const branchLabel = project.branch ? project.branch : "HEAD unborn";
        const branchBadge = el("span", "badge badge-info mono", branchLabel);
        if (project.branch) {
          branchBadge.title = project.branch;
        }
        badges.appendChild(branchBadge);
        if (project.dirty) {
          badges.appendChild(
            el("span", "badge badge-warn", `Dirty (${project.dirty_files_count})`)
          );
        } else {
          badges.appendChild(el("span", "badge badge-ok", "Clean"));
        }
      } else {
        badges.appendChild(el("span", "badge badge-neutral", "Non-Git"));
      }
      top.appendChild(badges);
      card.appendChild(top);

      const commitEl = el("div", "workspace-commit");
      if (project.last_commit) {
        const subjectLine = el("div", "commit-subject-line");
        subjectLine.appendChild(
          el("span", "commit-sha mono", project.last_commit.sha.slice(0, 7))
        );
        const subjectSpan = el("span", "commit-subject-text", project.last_commit.subject);
        subjectSpan.title = project.last_commit.subject;
        subjectLine.appendChild(subjectSpan);
        commitEl.appendChild(subjectLine);
        commitEl.appendChild(
          el(
            "span",
            "commit-meta mono",
            `${formatTimestamp(project.last_commit.timestamp)} · ${project.last_commit.author}`
          )
        );
      } else if (project.is_git_repo) {
        commitEl.textContent = "No commits yet in this repository.";
      } else {
        commitEl.textContent = "Not initialized as a Git repository.";
      }
      card.appendChild(commitEl);

      const boardFiles = Array.isArray(project.agent_board_files)
        ? project.agent_board_files
        : [];
      const boardRow = el("div", "board-files-row");
      if (boardFiles.length >= 3) {
        const details = el("details", "board-files-disclosure");
        if (state.workspaceBoardExpanded[project.name]) {
          details.open = true;
        }
        details.addEventListener("toggle", () => {
          state.workspaceBoardExpanded[project.name] = details.open;
        });
        const summary = el("summary", "board-files-summary");
        summary.appendChild(el("span", "board-label", ".agent-board:"));
        summary.appendChild(el("span", "mono", summarizeBoardFiles(boardFiles)));
        details.appendChild(summary);
        details.appendChild(el("div", "board-files-list mono", boardFiles.join(" · ")));
        boardRow.appendChild(details);
      } else {
        boardRow.appendChild(el("span", "board-label", ".agent-board:"));
        if (boardFiles.length > 0) {
          boardRow.appendChild(el("span", "board-files-inline mono", boardFiles.join(" · ")));
        } else {
          boardRow.appendChild(el("span", "panel-meta", "None"));
        }
      }
      card.appendChild(boardRow);

      list.appendChild(card);
    }

    els.workspacesBody.appendChild(list);
  }

  function syncSelectOptions(selectEl, values, defaultLabel, currentValue) {
    clearNode(selectEl);
    const defaultOption = el("option", "", defaultLabel);
    defaultOption.value = "";
    selectEl.appendChild(defaultOption);

    const seen = new Set();
    for (const value of values) {
      if (!value || seen.has(value)) {
        continue;
      }
      seen.add(value);
      const opt = el("option", "", value);
      opt.value = value;
      selectEl.appendChild(opt);
    }

    if (currentValue && !seen.has(currentValue)) {
      const extra = el("option", "", currentValue);
      extra.value = currentValue;
      selectEl.appendChild(extra);
    }

    selectEl.value = currentValue;
  }

  function runStatusBadgeVariant(status) {
    const normalized = String(status || "").trim().toLowerCase();
    if (normalized === "ok" || normalized === "pass") {
      return "ok";
    }
    if (normalized === "fail" || normalized === "error") {
      return "danger";
    }
    return "neutral";
  }

  function renderTelemetry(telemetry) {
    state.latestTelemetry = telemetry;
    const statusInfo = collectorStatusMeta(telemetry.status);
    setBadge(els.telemetryStatusBadge, statusInfo.label, statusInfo.variant);
    const runs = Array.isArray(telemetry.runs) ? telemetry.runs : [];
    const isExpanded = Boolean(state.overviewTelemetryExpanded);
    const visibleRuns = isExpanded ? runs : runs.slice(0, DEFAULT_OVERVIEW_TELEMETRY_LIMIT);

    els.telemetrySummary.textContent =
      runs.length === 0
        ? `0 of ${telemetry.filtered_runs} matching (${telemetry.total_runs} total)`
        : `Showing ${visibleRuns.length} of ${telemetry.filtered_runs} matching (${telemetry.total_runs} total)`;
    setNotice(els.telemetryNotice, telemetry.error, telemetry.status === "unavailable");

    els.kpiTotalRuns.textContent = String(telemetry.total_runs);
    els.kpiOkPass.textContent = String(telemetry.ok_count + telemetry.pass_count);
    els.kpiOkPassDetail.textContent = `OK: ${telemetry.ok_count} · Pass: ${telemetry.pass_count}`;
    els.kpiFailRuns.textContent = String(telemetry.fail_count);
    els.kpiPassRate.textContent =
      telemetry.pass_rate_percent !== null ? formatPercent(telemetry.pass_rate_percent) : "N/A";
    els.kpiSuccessRate.textContent =
      telemetry.success_rate_percent !== null
        ? `Success: ${formatPercent(telemetry.success_rate_percent)}`
        : "No graded runs";

    syncSelectOptions(
      els.filterProject,
      telemetry.available_projects || [],
      "All projects",
      state.filters.project
    );
    syncSelectOptions(
      els.filterRole,
      telemetry.available_roles || [],
      "All roles",
      state.filters.role
    );
    syncSelectOptions(
      els.filterStatus,
      telemetry.available_statuses || [],
      "All statuses",
      state.filters.status
    );

    clearNode(els.telemetryTableBody);
    if (els.telemetryDisclosureBar) {
      clearNode(els.telemetryDisclosureBar);
      els.telemetryDisclosureBar.classList.add("hidden");
    }

    if (runs.length === 0) {
      const row = el("tr");
      const hasFilters = Boolean(state.filters.project || state.filters.role || state.filters.status);
      const cell = el(
        "td",
        "table-empty",
        hasFilters
          ? "No telemetry runs match the selected filters."
          : "No agent telemetry runs recorded yet."
      );
      cell.colSpan = 5;
      row.appendChild(cell);
      els.telemetryTableBody.appendChild(row);
      return;
    }

    const seenSignatures = new Map();
    for (const run of visibleRuns) {
      const row = el("tr");
      row.appendChild(el("td", "cell-ts mono", formatTimestamp(run.ts)));
      row.appendChild(el("td", "cell-project mono", run.project));

      const roleCell = el("td");
      const normalizedRole = String(run.role || "").trim().toLowerCase();
      if (AGENT_ROLES.includes(normalizedRole)) {
        const roleBtn = el("button", "badge badge-info badge-link", run.role);
        roleBtn.type = "button";
        roleBtn.title = `Open ${run.role} tab`;
        roleBtn.addEventListener("click", () => {
          setActiveTab(normalizedRole, { focusTab: true });
        });
        roleCell.appendChild(roleBtn);
      } else {
        roleCell.appendChild(el("span", "badge badge-info", run.role));
      }
      row.appendChild(roleCell);

      const statusCell = el("td");
      statusCell.appendChild(
        el(
          "span",
          `badge badge-${runStatusBadgeVariant(run.status)}`,
          String(run.status).toUpperCase()
        )
      );
      row.appendChild(statusCell);

      const dupIdx = nextDuplicateIndex(seenSignatures, buildRunSignature(run));
      const notesCell = el("td", "cell-notes");
      notesCell.appendChild(
        createClampableNote({
          text: run.notes,
          fallback: "—",
          clampLines: NOTE_CLAMP_2_LINES,
          maxChars: NOTE_CLAMP_2_CHARS,
          key: buildRunNoteKey("overview", run, dupIdx),
          noteIdPrefix: "ov-note",
        })
      );
      row.appendChild(notesCell);
      els.telemetryTableBody.appendChild(row);
    }

    if (els.telemetryDisclosureBar && runs.length > DEFAULT_OVERVIEW_TELEMETRY_LIMIT) {
      els.telemetryDisclosureBar.classList.remove("hidden");
      els.telemetryDisclosureBar.appendChild(
        el(
          "span",
          "panel-meta mono",
          `Showing ${visibleRuns.length} of ${runs.length} matching runs`
        )
      );
      const toggleBtn = el(
        "button",
        "btn-secondary btn-disclosure",
        isExpanded ? "Show fewer" : `Show all ${runs.length} runs`
      );
      toggleBtn.type = "button";
      toggleBtn.setAttribute("aria-expanded", String(isExpanded));
      toggleBtn.addEventListener("click", () => {
        state.overviewTelemetryExpanded = !state.overviewTelemetryExpanded;
        if (state.latestTelemetry) {
          renderTelemetry(state.latestTelemetry);
        }
      });
      els.telemetryDisclosureBar.appendChild(toggleBtn);
    }
  }

  function createWorkloadCommandBox(text) {
    const commandStr = String(text || "");
    const box = el("p", "workload-command mono");
    if (commandStr) {
      box.title = commandStr;
    }
    box.appendChild(el("span", "workload-command-text", commandStr));
    return box;
  }

  function createWorkloadProcessItem(proc) {
    const item = el("article", "workload-item");
    const header = el("div", "workload-item-header");

    const left = el("div", "workspace-badges");
    left.appendChild(
      el("span", "badge badge-ok", proc.category === "pytest" ? "pytest" : "chromium")
    );
    left.appendChild(el("span", "badge badge-neutral mono", `PID ${proc.pid}`));
    header.appendChild(left);

    header.appendChild(
      el(
        "span",
        "workload-item-stats mono",
        `Up ${formatDuration(proc.elapsed_seconds)} · CPU ${proc.cpu_percent.toFixed(1)}% · Mem ${proc.mem_percent.toFixed(1)}%`
      )
    );
    item.appendChild(header);
    item.appendChild(createWorkloadCommandBox(proc.command));
    return item;
  }

  function createWorkloadContainerItem(container) {
    const item = el("article", "workload-item");
    const header = el("div", "workload-item-header");

    const left = el("div", "workspace-badges");
    const displayName =
      container.names && container.names.length > 0
        ? container.names.join(", ")
        : container.id.slice(0, 12);
    left.appendChild(el("span", "badge badge-ok", container.state || "running"));
    const nameBadge = el("span", "badge badge-info mono", displayName);
    nameBadge.title = displayName;
    left.appendChild(nameBadge);
    header.appendChild(left);

    header.appendChild(
      el(
        "span",
        "workload-item-stats mono",
        `${container.id.slice(0, 12)} · ${container.status || "Active"}`
      )
    );
    item.appendChild(header);

    const detail = container.created
      ? `${container.image} · Created: ${container.created}`
      : container.image;
    item.appendChild(createWorkloadCommandBox(detail));
    return item;
  }

  function renderWorkloads(workloads) {
    state.latestWorkloads = workloads;
    const statusInfo = collectorStatusMeta(workloads.status);
    setBadge(els.workloadsStatusBadge, statusInfo.label, statusInfo.variant);
    els.workloadsUser.textContent = `user: ${workloads.user}`;
    setNotice(els.workloadsNotice, workloads.error, workloads.status === "unavailable");

    els.countPytest.textContent = String(workloads.pytest_count);
    els.countChromium.textContent = String(workloads.chromium_count);
    els.countPodman.textContent = String(workloads.podman_count);

    clearNode(els.workloadsList);

    const processes = Array.isArray(workloads.processes) ? workloads.processes : [];
    const containers = Array.isArray(workloads.containers) ? workloads.containers : [];
    const activeItems = [
      ...processes.map((proc) => ({ kind: "process", data: proc })),
      ...containers.map((container) => ({ kind: "container", data: container })),
    ];
    const isIdle = activeItems.length === 0;

    if (els.workloadsPanel) {
      els.workloadsPanel.classList.toggle("is-idle", isIdle);
    }

    if (isIdle) {
      els.workloadsList.appendChild(
        el("div", "workload-idle-strip", "Idle — no active workloads")
      );
      return;
    }

    const isExpanded = Boolean(state.workloadsExpanded.overview);
    const visibleItems = isExpanded
      ? activeItems
      : activeItems.slice(0, DEFAULT_OVERVIEW_WORKLOADS_LIMIT);

    const grid = el("div", "workloads-active-grid");
    for (const item of visibleItems) {
      if (item.kind === "process") {
        grid.appendChild(createWorkloadProcessItem(item.data));
      } else {
        grid.appendChild(createWorkloadContainerItem(item.data));
      }
    }
    els.workloadsList.appendChild(grid);

    if (activeItems.length > DEFAULT_OVERVIEW_WORKLOADS_LIMIT) {
      const disclosureBar = el("div", "table-disclosure-bar");
      disclosureBar.appendChild(
        el(
          "span",
          "panel-meta mono",
          `Showing ${visibleItems.length} of ${activeItems.length} active workloads`
        )
      );
      const toggleBtn = el(
        "button",
        "btn-secondary btn-disclosure",
        isExpanded ? "Show fewer" : `Show all ${activeItems.length} active workloads`
      );
      toggleBtn.type = "button";
      toggleBtn.setAttribute("aria-expanded", String(isExpanded));
      toggleBtn.addEventListener("click", () => {
        state.workloadsExpanded.overview = !state.workloadsExpanded.overview;
        if (state.latestWorkloads) {
          renderWorkloads(state.latestWorkloads);
        }
      });
      disclosureBar.appendChild(toggleBtn);
      els.workloadsList.appendChild(disclosureBar);
    }
  }

  function agentStatusBadgeMeta(agent) {
    if (agent.is_running) {
      let label = "Running";
      if (agent.active_cycle !== null && agent.active_cycle !== undefined) {
        label = `Running · C${agent.active_cycle}`;
      } else if (agent.active_stage === "BOSS-PLAN") {
        label = "Running · Plan";
      } else if (agent.active_stage === "BOSS-SHIP") {
        label = "Running · Ship";
      }
      const title = [agent.active_ticket_key, agent.active_stage].filter(Boolean).join(" · ");
      return { label, variant: "info", isLive: true, title };
    }
    if (agent.latest_status) {
      return {
        label: String(agent.latest_status).toUpperCase(),
        variant: runStatusBadgeVariant(agent.latest_status),
        isLive: false,
        title: "",
      };
    }
    return { label: "Idle", variant: "neutral", isLive: false, title: "" };
  }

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

  const AGENT_REPORT_LABELS = Object.freeze({
    boss: "Spec",
    dev: "Dev Handoff",
    qa: "QA Report",
    "ui-grader": "UI Grade",
  });

  function getAgentActiveView(role) {
    return state.agentActiveView && state.agentActiveView[role] === "history"
      ? "history"
      : "report";
  }

  function getAgentReportLabel(agent) {
    const role = agent && typeof agent.role === "string" ? agent.role : "";
    if (Object.prototype.hasOwnProperty.call(AGENT_REPORT_LABELS, role)) {
      return AGENT_REPORT_LABELS[role];
    }
    return (agent && agent.artifact_filename) || "Report";
  }

  function formatAgentLiveContext(agent, activeCount) {
    const parts = [];
    if (agent && agent.active_ticket_key) {
      parts.push(String(agent.active_ticket_key));
    }
    if (agent && agent.active_stage) {
      parts.push(String(agent.active_stage));
    }
    if (activeCount > 0) {
      parts.push(`${activeCount} active workload${activeCount === 1 ? "" : "s"}`);
    }
    return parts.join(" · ");
  }

  function getArtifactPreviewMode(role) {
    return state.artifactPreviewMode[role] === "raw" ? "raw" : "rendered";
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
              chipEl.title = classified.fullPath;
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
    if (normalizedMode === "raw") {
      const pre = el(
        "pre",
        "artifact-preview artifact-preview-raw mono",
        normalizedText.trim() ? normalizedText : "(Empty file)"
      );
      pre.setAttribute("data-preview-mode", "raw");
      return pre;
    }
    const rendered = el("div", "artifact-preview artifact-preview-rendered md-preview");
    rendered.setAttribute("data-preview-mode", "rendered");
    rendered.appendChild(renderMarkdownToFragment(normalizedText));
    return rendered;
  }

  function renderAgentView(agent) {
    const container = els.agentContainers[agent.role];
    if (!container) {
      return;
    }

    const tabBadge = els.tabStatusBadges[agent.role];
    const badgeMeta = agentStatusBadgeMeta(agent);
    if (tabBadge) {
      tabBadge.textContent = badgeMeta.label;
      tabBadge.className = `badge badge-${badgeMeta.variant} tab-badge${badgeMeta.isLive ? " is-live-running" : ""}`;
      if (badgeMeta.title) {
        tabBadge.title = badgeMeta.title;
      } else {
        tabBadge.removeAttribute("title");
      }
    }

    if (agent.role === "boss" && els.bossAgentDetailsMeta) {
      const ratePart =
        agent.success_rate_percent !== null ? formatPercent(agent.success_rate_percent) : "N/A";
      els.bossAgentDetailsMeta.textContent = `${agent.total_runs} runs · ${ratePart} · ${agent.artifact_filename}`;
    }

    clearNode(container);

    const allRuns = Array.isArray(agent.runs) ? agent.runs : [];
    const activeProcesses = Array.isArray(agent.active_processes) ? agent.active_processes : [];
    const activeContainers = Array.isArray(agent.active_containers) ? agent.active_containers : [];
    const activeWorkloads = [
      ...activeProcesses.map((proc) => ({ kind: "process", data: proc })),
      ...activeContainers.map((containerItem) => ({ kind: "container", data: containerItem })),
    ];
    const activeCount = activeWorkloads.length;

    // Window 1: Agent Summary & Latest Activity
    const summaryPanel = el("section", "panel agent-summary-panel");
    const summaryHeader = el("div", "panel-header");
    const titleWrap = el("div", "panel-title-wrap");
    titleWrap.appendChild(el("h2", "panel-title", `${agent.label} Agent`));
    titleWrap.appendChild(
      el(
        "span",
        "panel-meta mono",
        agent.description
          ? `${agent.artifact_filename} · ${agent.description}`
          : agent.artifact_filename
      )
    );
    summaryHeader.appendChild(titleWrap);

    const headerBadges = el("div", "workspace-badges agent-summary-status");
    if (agent.is_running) {
      const liveContextText = formatAgentLiveContext(agent, activeCount);
      if (liveContextText) {
        headerBadges.appendChild(el("span", "agent-live-context mono", liveContextText));
      }
      const liveBadge = el("span", "badge badge-info is-live-running", badgeMeta.label);
      if (badgeMeta.title) {
        liveBadge.title = badgeMeta.title;
      }
      headerBadges.appendChild(liveBadge);
    } else if (agent.latest_status) {
      headerBadges.appendChild(
        el(
          "span",
          `badge badge-${runStatusBadgeVariant(agent.latest_status)}`,
          String(agent.latest_status).toUpperCase()
        )
      );
    } else {
      headerBadges.appendChild(el("span", "badge badge-neutral", "Idle"));
    }
    summaryHeader.appendChild(headerBadges);
    summaryPanel.appendChild(summaryHeader);

    const summaryBody = el("div", "panel-body agent-summary-body");

    const workloadCountLabel =
      activeCount > 0 ? `${activeCount} active workload${activeCount === 1 ? "" : "s"}` : "";
    let successRateSub = "No active workloads";
    if (agent.is_running) {
      if (agent.active_stage && workloadCountLabel) {
        successRateSub = `${agent.active_stage} · ${workloadCountLabel}`;
      } else if (workloadCountLabel) {
        successRateSub = workloadCountLabel;
      } else if (agent.active_stage) {
        successRateSub = `Active · ${agent.active_stage}`;
      } else {
        successRateSub = "Active";
      }
    } else if (workloadCountLabel) {
      successRateSub = workloadCountLabel;
    }

    const kpiStrip = el("div", "kpi-strip");
    const kpis = [
      {
        label: "Total Runs",
        value: String(agent.total_runs),
        sub: "Recorded telemetry runs",
      },
      {
        label: "OK / Pass",
        value: String(agent.ok_count + agent.pass_count),
        sub: `OK: ${agent.ok_count} · Pass: ${agent.pass_count}`,
      },
      {
        label: "Fail",
        value: String(agent.fail_count),
        sub: "Failed / error runs",
      },
      {
        label: "Success Rate",
        value:
          agent.success_rate_percent !== null ? formatPercent(agent.success_rate_percent) : "N/A",
        sub: successRateSub,
      },
    ];

    for (const kpi of kpis) {
      const card = el("div", "kpi-card");
      card.appendChild(el("span", "kpi-label", kpi.label));
      card.appendChild(el("span", "kpi-value mono", kpi.value));
      card.appendChild(el("span", "kpi-sub", kpi.sub));
      kpiStrip.appendChild(card);
    }
    summaryBody.appendChild(kpiStrip);

    const latestBox = el("div", "agent-latest-box");
    const latestHeader = el("div", "agent-latest-header");
    latestHeader.appendChild(el("span", "agent-latest-title", "Latest Activity"));

    if (agent.latest_run) {
      const latestMetaText = [
        formatTimestamp(agent.latest_run.ts),
        agent.latest_run.project,
        String(agent.latest_run.status || "").toUpperCase(),
      ]
        .filter(Boolean)
        .join(" · ");
      latestHeader.appendChild(el("span", "panel-meta mono", latestMetaText));
      latestBox.appendChild(latestHeader);
      latestBox.appendChild(
        createClampableNote({
          text: agent.latest_run.notes,
          fallback: "No notes recorded for this run.",
          clampLines: NOTE_CLAMP_2_LINES,
          maxChars: NOTE_CLAMP_2_CHARS,
          key: buildRunNoteKey(`agent-latest:${agent.role}`, agent.latest_run, 0),
          textClass: "agent-latest-notes note-text",
          noteIdPrefix: `ag-latest-${agent.role}`,
        })
      );
    } else {
      latestBox.appendChild(latestHeader);
      latestBox.appendChild(
        el(
          "p",
          "agent-latest-notes note-text is-fallback",
          `No ${agent.label} runs recorded in runs.jsonl yet.`
        )
      );
    }
    summaryBody.appendChild(latestBox);
    summaryPanel.appendChild(summaryBody);
    container.appendChild(summaryPanel);

    const activeView = getAgentActiveView(agent.role);
    const isReportView = activeView === "report";
    const runCount = Number.isFinite(agent.total_runs) ? agent.total_runs : allRuns.length;
    const reportLabel = getAgentReportLabel(agent);
    const roleKey = String(agent.role || "agent");
    const reportTabId = `agent-${roleKey}-tab-report`;
    const historyTabId = `agent-${roleKey}-tab-history`;
    const reportPanelId = `agent-${roleKey}-panel-report`;
    const historyPanelId = `agent-${roleKey}-panel-history`;

    // Inline segmented view switcher: primary document first, Run History on demand
    const subviewBar = el("div", "agent-subview-bar");
    const viewSwitcher = el("div", "agent-view-switcher");
    viewSwitcher.setAttribute("role", "tablist");
    viewSwitcher.setAttribute("aria-label", `${agent.label} agent views`);

    const reportViewBtn = el(
      "button",
      `agent-view-switch-btn${isReportView ? " is-active" : ""}`,
      reportLabel
    );
    reportViewBtn.type = "button";
    reportViewBtn.id = reportTabId;
    reportViewBtn.setAttribute("role", "tab");
    reportViewBtn.setAttribute("data-agent-view", "report");
    reportViewBtn.setAttribute("aria-selected", String(isReportView));
    reportViewBtn.setAttribute("aria-controls", reportPanelId);
    reportViewBtn.tabIndex = isReportView ? 0 : -1;

    const historyViewBtn = el(
      "button",
      `agent-view-switch-btn${!isReportView ? " is-active" : ""}`,
      `Run History (${runCount})`
    );
    historyViewBtn.type = "button";
    historyViewBtn.id = historyTabId;
    historyViewBtn.setAttribute("role", "tab");
    historyViewBtn.setAttribute("data-agent-view", "history");
    historyViewBtn.setAttribute("aria-selected", String(!isReportView));
    historyViewBtn.setAttribute("aria-controls", historyPanelId);
    historyViewBtn.tabIndex = !isReportView ? 0 : -1;

    viewSwitcher.appendChild(reportViewBtn);
    viewSwitcher.appendChild(historyViewBtn);
    subviewBar.appendChild(viewSwitcher);
    container.appendChild(subviewBar);

    // Primary View (Default): Full-Width .agent-board Document Preview
    const artifactPanel = el(
      "section",
      `panel agent-artifact-panel${isReportView ? "" : " hidden"}`
    );
    artifactPanel.id = reportPanelId;
    artifactPanel.setAttribute("role", "tabpanel");
    artifactPanel.setAttribute("aria-labelledby", reportTabId);
    artifactPanel.hidden = !isReportView;
    const artifactHeader = el("div", "panel-header");
    const artifactTitleWrap = el("div", "panel-title-wrap");
    artifactTitleWrap.appendChild(el("h3", "panel-title", `${agent.artifact_filename} Preview`));
    const artifacts = agent.artifacts || [];
    artifactTitleWrap.appendChild(
      el(
        "span",
        "panel-meta mono",
        `${artifacts.length} project${artifacts.length === 1 ? "" : "s"}`
      )
    );
    artifactHeader.appendChild(artifactTitleWrap);

    let activeArtifact = null;
    if (artifacts.length > 0) {
      const preferredProject = state.selectedArtifactProject[agent.role];
      activeArtifact =
        artifacts.find((item) => item.project === preferredProject) || artifacts[0];
      state.selectedArtifactProject[agent.role] = activeArtifact.project;
    }

    const artifactHeaderActions = el("div", "artifact-header-actions");
    const currentPreviewMode = getArtifactPreviewMode(agent.role);
    let renderedModeBtn = null;
    let rawModeBtn = null;

    if (activeArtifact && !activeArtifact.error) {
      const modeToggle = el("div", "artifact-mode-toggle");
      modeToggle.setAttribute("role", "group");
      modeToggle.setAttribute("aria-label", `${agent.artifact_filename} preview display mode`);

      renderedModeBtn = el(
        "button",
        `artifact-mode-btn${currentPreviewMode === "rendered" ? " is-active" : ""}`,
        "Rendered"
      );
      renderedModeBtn.type = "button";
      renderedModeBtn.setAttribute("data-preview-mode", "rendered");
      renderedModeBtn.setAttribute("aria-pressed", String(currentPreviewMode === "rendered"));

      rawModeBtn = el(
        "button",
        `artifact-mode-btn${currentPreviewMode === "raw" ? " is-active" : ""}`,
        "Raw"
      );
      rawModeBtn.type = "button";
      rawModeBtn.setAttribute("data-preview-mode", "raw");
      rawModeBtn.setAttribute("aria-pressed", String(currentPreviewMode === "raw"));

      modeToggle.appendChild(renderedModeBtn);
      modeToggle.appendChild(rawModeBtn);
      artifactHeaderActions.appendChild(modeToggle);
    }

    if (artifactHeaderActions.childNodes.length > 0) {
      artifactHeader.appendChild(artifactHeaderActions);
    }
    artifactPanel.appendChild(artifactHeader);

    const artifactBody = el("div", "panel-body");

    if (artifacts.length === 0) {
      const emptyDoc = el("div", "empty-state");
      emptyDoc.appendChild(el("span", "badge badge-neutral", "No Document"));
      emptyDoc.appendChild(
        el(
          "span",
          "empty-state-title",
          `No workspace project currently has .agent-board/${agent.artifact_filename}`
        )
      );
      artifactBody.appendChild(emptyDoc);
    } else {
      if (artifacts.length > 1) {
        const projectTabs = el("div", "artifact-project-tabs");
        projectTabs.setAttribute("role", "group");
        projectTabs.setAttribute("aria-label", `Select project for ${agent.artifact_filename}`);
        for (const item of artifacts) {
          const btn = el(
            "button",
            `artifact-project-btn${item.project === activeArtifact.project ? " is-active" : ""}`,
            item.project
          );
          btn.type = "button";
          btn.setAttribute("aria-pressed", String(item.project === activeArtifact.project));
          btn.addEventListener("click", () => {
            state.selectedArtifactProject[agent.role] = item.project;
            renderAgentView(agent);
          });
          projectTabs.appendChild(btn);
        }
        artifactBody.appendChild(projectTabs);
      }

      const metaBar = el("div", "artifact-meta-bar");
      const metaLeft = el("div", "workspace-badges");
      const pathLabel =
        artifacts.length === 1
          ? `${activeArtifact.project} · ${activeArtifact.relative_path}`
          : activeArtifact.relative_path;
      metaLeft.appendChild(el("span", "mono", pathLabel));
      if (activeArtifact.truncated) {
        metaLeft.appendChild(el("span", "badge badge-warn", "Truncated preview"));
      }
      metaBar.appendChild(metaLeft);

      const metaDetails = [];
      if (activeArtifact.updated_at) {
        metaDetails.push(`Updated ${formatTimestamp(activeArtifact.updated_at)}`);
      }
      if (!activeArtifact.error) {
        metaDetails.push(
          `${activeArtifact.line_count} lines · ${formatBytes(activeArtifact.size_bytes)}`
        );
      }
      metaBar.appendChild(el("span", "mono", metaDetails.join(" · ")));
      artifactBody.appendChild(metaBar);

      const relatedFiles = Array.isArray(activeArtifact.related_files)
        ? activeArtifact.related_files
        : [];
      if (relatedFiles.length > 0) {
        const screenshotsRow = el("div", "board-files-row artifact-screenshots-row");
        const expandKey = `${agent.role}:${activeArtifact.project}`;
        const details = el("details", "board-files-disclosure artifact-screenshots-disclosure");
        if (state.artifactScreenshotsExpanded[expandKey]) {
          details.open = true;
        }
        details.addEventListener("toggle", () => {
          state.artifactScreenshotsExpanded[expandKey] = details.open;
        });

        const summary = el("summary", "board-files-summary artifact-screenshots-summary");
        summary.appendChild(el("span", "board-label", "Screenshots"));
        summary.appendChild(document.createTextNode(" "));
        const countText =
          relatedFiles.length === 1 ? "(1 file)" : `(${relatedFiles.length} files)`;
        summary.appendChild(el("span", "artifact-screenshots-count mono", countText));
        details.appendChild(summary);

        const filesList = el("ul", "board-files-list artifact-screenshots-list mono");
        for (const filePath of relatedFiles) {
          filesList.appendChild(el("li", "", String(filePath)));
        }
        details.appendChild(filesList);

        screenshotsRow.appendChild(details);
        artifactBody.appendChild(screenshotsRow);
      }

      if (activeArtifact.error) {
        artifactBody.appendChild(el("div", "alert-banner alert-danger", activeArtifact.error));
      } else {
        let previewNode = createArtifactPreviewElement(activeArtifact, currentPreviewMode);
        artifactBody.appendChild(previewNode);

        const applyPreviewMode = (nextMode) => {
          const resolvedMode = nextMode === "raw" ? "raw" : "rendered";
          state.artifactPreviewMode[agent.role] = resolvedMode;
          const isRendered = resolvedMode === "rendered";
          if (renderedModeBtn) {
            renderedModeBtn.classList.toggle("is-active", isRendered);
            renderedModeBtn.setAttribute("aria-pressed", String(isRendered));
          }
          if (rawModeBtn) {
            rawModeBtn.classList.toggle("is-active", !isRendered);
            rawModeBtn.setAttribute("aria-pressed", String(!isRendered));
          }
          if (previewNode.getAttribute("data-preview-mode") !== resolvedMode) {
            const nextPreview = createArtifactPreviewElement(activeArtifact, resolvedMode);
            previewNode.replaceWith(nextPreview);
            previewNode = nextPreview;
          }
        };

        if (renderedModeBtn) {
          renderedModeBtn.addEventListener("click", () => {
            applyPreviewMode("rendered");
          });
        }
        if (rawModeBtn) {
          rawModeBtn.addEventListener("click", () => {
            applyPreviewMode("raw");
          });
        }
      }
    }

    artifactPanel.appendChild(artifactBody);
    container.appendChild(artifactPanel);

    // Secondary View (On-Demand): Full-Width Live Workloads & Run History
    const activityPanel = el(
      "section",
      `panel agent-activity-panel${!isReportView ? "" : " hidden"}`
    );
    activityPanel.id = historyPanelId;
    activityPanel.setAttribute("role", "tabpanel");
    activityPanel.setAttribute("aria-labelledby", historyTabId);
    activityPanel.hidden = isReportView;
    const activityHeader = el("div", "panel-header");
    const activityTitleWrap = el("div", "panel-title-wrap");
    activityTitleWrap.appendChild(el("h3", "panel-title", "Process & Run History"));
    activityTitleWrap.appendChild(
      el("span", "panel-meta mono", `${allRuns.length} of ${agent.total_runs} runs`)
    );
    activityHeader.appendChild(activityTitleWrap);
    if (agent.is_running && activeCount > 0) {
      activityHeader.appendChild(el("span", "badge badge-info", `${activeCount} Active`));
    } else if (agent.is_running) {
      activityHeader.appendChild(
        el(
          "span",
          "panel-meta mono",
          agent.active_stage ? `Active · ${agent.active_stage}` : "Active"
        )
      );
    } else {
      activityHeader.appendChild(el("span", "panel-meta mono", "Idle"));
    }
    activityPanel.appendChild(activityHeader);

    const activityBody = el("div", "panel-body agent-section-stack");

    // Live Workloads subsection
    const workloadsSub = el("div", "agent-subsection");
    const workloadsSubHeader = el("div", "agent-subsection-header");
    workloadsSubHeader.appendChild(el("h4", "agent-subsection-title", "Live Workloads"));
    const expectedText =
      agent.workload_categories && agent.workload_categories.length > 0
        ? `Monitors: ${agent.workload_categories.join(", ")}`
        : "Orchestrator role";
    workloadsSubHeader.appendChild(el("span", "panel-meta mono", expectedText));
    workloadsSub.appendChild(workloadsSubHeader);

    if (activeWorkloads.length === 0) {
      const activeCtx = [agent.active_ticket_key, agent.active_stage].filter(Boolean).join(" · ");
      const idleMsg =
        agent.is_running && activeCtx
          ? `Active in crew (${activeCtx}) — no child workloads running`
          : agent.workload_categories && agent.workload_categories.length > 0
            ? `Idle — no active ${agent.workload_categories.join(" / ")} workloads`
            : "Idle — orchestration runs tracked via telemetry and SPEC.md";
      workloadsSub.appendChild(el("div", "workload-idle-strip", idleMsg));
    } else {
      const workloadsExpanded = Boolean(state.workloadsExpanded[agent.role]);
      const visibleWorkloads = workloadsExpanded
        ? activeWorkloads
        : activeWorkloads.slice(0, DEFAULT_AGENT_WORKLOADS_LIMIT);
      const list = el("div", "workloads-list");
      for (const item of visibleWorkloads) {
        if (item.kind === "process") {
          list.appendChild(createWorkloadProcessItem(item.data));
        } else {
          list.appendChild(createWorkloadContainerItem(item.data));
        }
      }
      workloadsSub.appendChild(list);

      if (activeWorkloads.length > DEFAULT_AGENT_WORKLOADS_LIMIT) {
        const wlDisclosure = el("div", "table-disclosure-bar");
        wlDisclosure.appendChild(
          el(
            "span",
            "panel-meta mono",
            `Showing ${visibleWorkloads.length} of ${activeWorkloads.length} active workloads`
          )
        );
        const wlToggleBtn = el(
          "button",
          "btn-secondary btn-disclosure",
          workloadsExpanded ? "Show fewer" : `Show all ${activeWorkloads.length} active workloads`
        );
        wlToggleBtn.type = "button";
        wlToggleBtn.setAttribute("aria-expanded", String(workloadsExpanded));
        wlToggleBtn.addEventListener("click", () => {
          state.workloadsExpanded[agent.role] = !state.workloadsExpanded[agent.role];
          renderAgentView(agent);
        });
        wlDisclosure.appendChild(wlToggleBtn);
        workloadsSub.appendChild(wlDisclosure);
      }
    }
    activityBody.appendChild(workloadsSub);

    // Run History subsection (deduplicated against Latest Activity)
    const deduplicatedLatest = Boolean(
      agent.latest_run && allRuns.length > 0 && isSameRun(agent.latest_run, allRuns[0])
    );
    const historyRuns = deduplicatedLatest ? allRuns.slice(1) : allRuns;
    const historyTitle = deduplicatedLatest ? "Earlier Runs" : "Recent Runs";
    const runsExpanded = Boolean(state.agentRunsExpanded[agent.role]);
    const visibleHistoryRuns = runsExpanded
      ? historyRuns
      : historyRuns.slice(0, DEFAULT_AGENT_RUNS_LIMIT);

    const historySub = el("div", "agent-subsection");
    const historySubHeader = el("div", "agent-subsection-header");
    historySubHeader.appendChild(el("h4", "agent-subsection-title", historyTitle));
    historySubHeader.appendChild(
      el(
        "span",
        "panel-meta mono",
        deduplicatedLatest ? `${historyRuns.length} earlier · role=${agent.role}` : `role=${agent.role}`
      )
    );
    historySub.appendChild(historySubHeader);

    const tableScroll = el("div", "table-scroll");
    const table = el("table", "data-table");
    table.setAttribute("aria-label", `${agent.label} run history`);

    const thead = el("thead");
    const headRow = el("tr");
    for (const heading of ["Timestamp", "Project", "Status", "Notes"]) {
      const th = el("th", "", heading);
      th.scope = "col";
      headRow.appendChild(th);
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el("tbody");
    if (allRuns.length === 0) {
      const emptyRow = el("tr");
      const emptyCell = el("td", "table-empty", `No ${agent.label} runs recorded yet.`);
      emptyCell.colSpan = 4;
      emptyRow.appendChild(emptyCell);
      tbody.appendChild(emptyRow);
    } else if (deduplicatedLatest && historyRuns.length === 0) {
      const singleRow = el("tr");
      const totalLabel =
        agent.total_runs === 1 ? "1 total run" : `${agent.total_runs} total runs`;
      const singleCell = el(
        "td",
        "table-empty",
        `Latest run is shown in Latest Activity above (${totalLabel}).`
      );
      singleCell.colSpan = 4;
      singleRow.appendChild(singleCell);
      tbody.appendChild(singleRow);
    } else {
      const seenSignatures = new Map();
      for (const run of visibleHistoryRuns) {
        const row = el("tr");
        row.appendChild(el("td", "cell-ts mono", formatTimestamp(run.ts)));
        row.appendChild(el("td", "cell-project mono", run.project));

        const statusCell = el("td");
        statusCell.appendChild(
          el(
            "span",
            `badge badge-${runStatusBadgeVariant(run.status)}`,
            String(run.status).toUpperCase()
          )
        );
        row.appendChild(statusCell);

        const dupIdx = nextDuplicateIndex(seenSignatures, buildRunSignature(run));
        const notesCell = el("td", "cell-notes");
        notesCell.appendChild(
          createClampableNote({
            text: run.notes,
            fallback: "—",
            clampLines: NOTE_CLAMP_2_LINES,
            maxChars: NOTE_CLAMP_2_CHARS,
            key: buildRunNoteKey(`agent-run:${agent.role}`, run, dupIdx),
            noteIdPrefix: `ag-run-${agent.role}`,
          })
        );
        row.appendChild(notesCell);
        tbody.appendChild(row);
      }
    }
    table.appendChild(tbody);
    tableScroll.appendChild(table);
    historySub.appendChild(tableScroll);

    if (historyRuns.length > DEFAULT_AGENT_RUNS_LIMIT) {
      const runsDisclosure = el("div", "table-disclosure-bar");
      const noun = deduplicatedLatest ? "earlier" : "recent";
      runsDisclosure.appendChild(
        el(
          "span",
          "panel-meta mono",
          `Showing ${visibleHistoryRuns.length} of ${historyRuns.length} ${noun} runs`
        )
      );
      const runsToggleBtn = el(
        "button",
        "btn-secondary btn-disclosure",
        runsExpanded ? "Show fewer" : `Show all ${historyRuns.length} ${noun} runs`
      );
      runsToggleBtn.type = "button";
      runsToggleBtn.setAttribute("aria-expanded", String(runsExpanded));
      runsToggleBtn.addEventListener("click", () => {
        state.agentRunsExpanded[agent.role] = !state.agentRunsExpanded[agent.role];
        renderAgentView(agent);
      });
      runsDisclosure.appendChild(runsToggleBtn);
      historySub.appendChild(runsDisclosure);
    }

    activityBody.appendChild(historySub);

    activityPanel.appendChild(activityBody);
    container.appendChild(activityPanel);

    const applyAgentView = (nextView, options = {}) => {
      const resolvedView = nextView === "history" ? "history" : "report";
      if (state.agentActiveView) {
        state.agentActiveView[agent.role] = resolvedView;
      }
      const showReport = resolvedView === "report";

      reportViewBtn.classList.toggle("is-active", showReport);
      reportViewBtn.setAttribute("aria-selected", String(showReport));
      reportViewBtn.tabIndex = showReport ? 0 : -1;

      historyViewBtn.classList.toggle("is-active", !showReport);
      historyViewBtn.setAttribute("aria-selected", String(!showReport));
      historyViewBtn.tabIndex = !showReport ? 0 : -1;

      artifactPanel.classList.toggle("hidden", !showReport);
      artifactPanel.hidden = !showReport;

      activityPanel.classList.toggle("hidden", showReport);
      activityPanel.hidden = showReport;

      if (options.focusTab) {
        const targetBtn = showReport ? reportViewBtn : historyViewBtn;
        if (typeof targetBtn.focus === "function") {
          targetBtn.focus();
        }
      }
    };

    reportViewBtn.addEventListener("click", () => {
      applyAgentView("report");
    });
    historyViewBtn.addEventListener("click", () => {
      applyAgentView("history");
    });

    const switchButtons = [
      { btn: reportViewBtn, view: "report" },
      { btn: historyViewBtn, view: "history" },
    ];
    switchButtons.forEach((entry, idx) => {
      entry.btn.addEventListener("keydown", (event) => {
        if (!event) {
          return;
        }
        let nextIdx = null;
        if (event.key === "ArrowRight") {
          nextIdx = (idx + 1) % switchButtons.length;
        } else if (event.key === "ArrowLeft") {
          nextIdx = (idx - 1 + switchButtons.length) % switchButtons.length;
        } else if (event.key === "Home") {
          nextIdx = 0;
        } else if (event.key === "End") {
          nextIdx = switchButtons.length - 1;
        }
        if (nextIdx !== null) {
          if (typeof event.preventDefault === "function") {
            event.preventDefault();
          }
          applyAgentView(switchButtons[nextIdx].view, { focusTab: true });
        }
      });
    });
  }

  function renderAgents(agentsPayload) {
    if (!agentsPayload || !Array.isArray(agentsPayload.agents)) {
      return;
    }
    state.latestAgents = agentsPayload;
    for (const agent of agentsPayload.agents) {
      renderAgentView(agent);
    }
  }

  function ticketStatusVariant(status) {
    const s = String(status || "").trim().toLowerCase();
    if (s === "done") return "ok";
    if (s === "blocked") return "danger";
    if (s === "in_progress" || s === "in_review") return "warn";
    if (s === "open") return "info";
    return "neutral";
  }

  function findLatestCrewRunForTicket(ticketId) {
    const runs = state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
    return runs.find((run) => run.ticket_id === ticketId) || null;
  }

  function findActiveCrewRunForProject(project) {
    const runs = state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
    return runs.find((run) => run.status === "running" && run.project === project) || null;
  }

  function formatCrewLiveActorLabel(run) {
    if (!run || run.status !== "running") {
      return "Starting…";
    }
    const roles = Array.isArray(run.active_roles) ? run.active_roles : [];
    const maxCycles = run.max_cycles || 3;
    const cycle = run.current_cycle;
    const cycleSuffix = cycle !== null && cycle !== undefined ? ` · C${cycle}/${maxCycles}` : "";
    const stage = String(run.current_stage || "");

    const hasQa = roles.includes("qa");
    const hasUi = roles.includes("ui-grader");
    if (hasQa && hasUi) {
      return `QA + UI${cycleSuffix}`;
    }
    if (hasQa) {
      return `QA${cycleSuffix}`;
    }
    if (hasUi) {
      return `UI${cycleSuffix}`;
    }
    if (roles.includes("dev")) {
      return `Dev${cycleSuffix}`;
    }
    if (roles.includes("ui-designer")) {
      return "Design";
    }
    if (roles.includes("boss")) {
      if (stage === "BOSS-SHIP") {
        return "Boss · Ship";
      }
      if (stage === "BOSS-PLAN") {
        return "Boss · Plan";
      }
      return "Boss";
    }
    return "Starting…";
  }

  function formatCrewRunLiveTooltip(run) {
    if (!run) {
      return "";
    }
    return [run.current_stage, run.pid ? `PID ${run.pid}` : null].filter(Boolean).join(" · ");
  }

  function formatStageTooltip(entries) {
    if (!entries || entries.length === 0) {
      return "";
    }
    return entries
      .map((entry) => {
        const parts = [entry.stage];
        if (entry.verdict) {
          parts.push(`verdict=${entry.verdict}`);
        }
        if (entry.exit_code !== null && entry.exit_code !== undefined) {
          parts.push(`exit=${entry.exit_code}`);
        }
        if (entry.started_at) {
          parts.push(`started ${formatTimestamp(entry.started_at)}`);
        }
        if (entry.finished_at) {
          parts.push(`finished ${formatTimestamp(entry.finished_at)}`);
        }
        return parts.join(" · ");
      })
      .join("\n");
  }

  function computeCrewPipelineSteps(ticketRun) {
    const history =
      ticketRun && Array.isArray(ticketRun.stage_history) ? ticketRun.stage_history : [];
    const maxCycles = (ticketRun && ticketRun.max_cycles) || 3;
    const isRunActive = Boolean(ticketRun && ticketRun.status === "running");

    const latestByStep = (stepName) => {
      for (let i = history.length - 1; i >= 0; i -= 1) {
        if (history[i].step === stepName) {
          return history[i];
        }
      }
      return null;
    };

    // 1. Boss (BOSS-PLAN)
    const bossEntry = latestByStep("boss");
    let bossStep = { key: "boss", title: "Boss", state: "pending", sub: "Pending", entries: [] };
    if (bossEntry) {
      bossStep.entries = [bossEntry];
      if (bossEntry.status === "running" && isRunActive) {
        bossStep.state = "active";
        bossStep.sub = "Plan";
      } else if (bossEntry.status === "failed") {
        bossStep.state = "failed";
        bossStep.sub =
          bossEntry.exit_code !== null && bossEntry.exit_code !== undefined
            ? `Exit ${bossEntry.exit_code}`
            : "Failed";
      } else if (bossEntry.status === "passed" || bossEntry.status === "completed") {
        bossStep.state = "passed";
        bossStep.sub = "Done";
      }
    }

    // 2. Design (UI-DESIGNER)
    const designEntry = latestByStep("design");
    const progressedPastDesign = history.some(
      (item) => item.step === "dev" || item.step === "verify" || item.step === "ship"
    );
    let designStep = {
      key: "design",
      title: "Design",
      state: "pending",
      sub: "Pending",
      entries: [],
    };
    if (designEntry) {
      designStep.entries = [designEntry];
      if (designEntry.status === "running" && isRunActive) {
        designStep.state = "active";
        designStep.sub = "Active";
      } else if (designEntry.status === "failed") {
        designStep.state = "failed";
        designStep.sub =
          designEntry.exit_code !== null && designEntry.exit_code !== undefined
            ? `Exit ${designEntry.exit_code}`
            : "Failed";
      } else if (designEntry.status === "passed" || designEntry.status === "completed") {
        designStep.state = "passed";
        designStep.sub = "Done";
      } else if (designEntry.status === "skipped") {
        designStep.state = "skipped";
        designStep.sub = "Skipped";
      }
    } else if ((ticketRun && ticketRun.skip_ui) || progressedPastDesign) {
      designStep.state = "skipped";
      designStep.sub = "Skipped";
    }

    // 3. Dev (latest DEV-C#)
    const devEntry = latestByStep("dev");
    let devStep = { key: "dev", title: "Dev", state: "pending", sub: "Pending", entries: [] };
    if (devEntry) {
      devStep.entries = [devEntry];
      const cLabel = devEntry.cycle !== null && devEntry.cycle !== undefined ? `C${devEntry.cycle}` : "C1";
      if (devEntry.status === "running" && isRunActive) {
        devStep.state = "active";
        devStep.sub =
          devEntry.cycle !== null && devEntry.cycle !== undefined
            ? `C${devEntry.cycle}/${maxCycles}`
            : "Active";
      } else if (devEntry.status === "failed") {
        devStep.state = "failed";
        devStep.sub =
          devEntry.exit_code !== null && devEntry.exit_code !== undefined
            ? `Exit ${devEntry.exit_code}`
            : `${cLabel} fail`;
      } else if (devEntry.status === "passed" || devEntry.status === "completed") {
        devStep.state = "passed";
        devStep.sub = `${cLabel} ok`;
      }
    }

    // 4. QA/UI (latest verify cycle)
    const verifyEntries = history.filter((item) => item.step === "verify");
    let verifyStep = {
      key: "verify",
      title: "QA/UI",
      state: "pending",
      sub: "Pending",
      entries: [],
    };
    if (verifyEntries.length > 0) {
      let latestCycle = verifyEntries[verifyEntries.length - 1].cycle;
      for (const item of verifyEntries) {
        if (item.cycle !== null && item.cycle !== undefined) {
          if (latestCycle === null || latestCycle === undefined || item.cycle > latestCycle) {
            latestCycle = item.cycle;
          }
        }
      }
      const latestVerifyEntries = verifyEntries.filter((item) => item.cycle === latestCycle);
      verifyStep.entries = latestVerifyEntries;
      const cTag = latestCycle !== null && latestCycle !== undefined ? `C${latestCycle}` : "C1";
      const runningVerify = isRunActive
        ? latestVerifyEntries.filter((item) => item.status === "running")
        : [];
      if (runningVerify.length > 0) {
        const qaActive = runningVerify.some((item) => item.role === "qa");
        const uiActive = runningVerify.some((item) => item.role === "ui-grader");
        verifyStep.state = "active";
        if (qaActive && uiActive) {
          verifyStep.sub = `QA+UI · ${cTag}`;
        } else if (qaActive) {
          verifyStep.sub = `QA · ${cTag}`;
        } else {
          verifyStep.sub = `UI · ${cTag}`;
        }
      } else if (
        latestVerifyEntries.some((item) => item.verdict === "fail" || item.status === "failed")
      ) {
        verifyStep.state = "failed";
        verifyStep.sub = `${cTag} fail`;
      } else if (
        latestVerifyEntries.every(
          (item) =>
            item.status === "passed" ||
            (item.status === "completed" && ticketRun && ticketRun.status === "succeeded")
        )
      ) {
        verifyStep.state = "passed";
        verifyStep.sub = `${cTag} pass`;
      } else if (latestVerifyEntries.some((item) => item.status === "completed")) {
        if (isRunActive) {
          verifyStep.state = "active";
          verifyStep.sub = `${cTag}…`;
        } else {
          verifyStep.state = "failed";
          verifyStep.sub = `${cTag} fail`;
        }
      }
    }

    // 5. Ship (BOSS-SHIP)
    const shipEntry = latestByStep("ship");
    let shipStep = { key: "ship", title: "Ship", state: "pending", sub: "Pending", entries: [] };
    if (shipEntry) {
      shipStep.entries = [shipEntry];
      if (shipEntry.status === "running" && isRunActive) {
        shipStep.state = "active";
        shipStep.sub = "Ship";
      } else if (shipEntry.status === "failed") {
        shipStep.state = "failed";
        shipStep.sub =
          shipEntry.exit_code !== null && shipEntry.exit_code !== undefined
            ? `Exit ${shipEntry.exit_code}`
            : "Failed";
      } else if (shipEntry.status === "passed" || shipEntry.status === "completed") {
        shipStep.state = "passed";
        shipStep.sub = "Shipped";
      }
    }

    return [bossStep, designStep, devStep, verifyStep, shipStep];
  }

  const STEPPER_STATE_GLYPHS = {
    pending: "○",
    active: "●",
    passed: "✓",
    failed: "✕",
    skipped: "–",
  };

  function renderBossCrewStepper(ticketRun) {
    if (!els.bossCrewStepper || !els.bossCrewStepperList) {
      return;
    }
    clearNode(els.bossCrewStepperList);
    if (!ticketRun) {
      els.bossCrewStepper.classList.add("hidden");
      return;
    }

    els.bossCrewStepper.classList.remove("hidden");
    const steps = computeCrewPipelineSteps(ticketRun);
    for (const step of steps) {
      const li = el("li", `crew-step is-${step.state}`);
      li.setAttribute("data-step", step.key);
      li.setAttribute("data-state", step.state);
      li.setAttribute("aria-label", `${step.title}: ${step.state} (${step.sub})`);
      if (step.state === "active") {
        li.setAttribute("aria-current", "step");
      }
      const tooltip = formatStageTooltip(step.entries);
      if (tooltip) {
        li.title = tooltip;
      }

      const head = el("div", "crew-step-head");
      const glyph = el("span", "crew-step-glyph", STEPPER_STATE_GLYPHS[step.state] || "○");
      glyph.setAttribute("aria-hidden", "true");
      head.appendChild(glyph);
      head.appendChild(el("span", "crew-step-title", step.title));
      li.appendChild(head);
      li.appendChild(el("span", "crew-step-sub mono", step.sub));

      els.bossCrewStepperList.appendChild(li);
    }
  }

  function renderBossCrewFriction(ticketRun) {
    if (!els.bossCrewFriction || !els.bossCrewFrictionLabel || !els.bossCrewFrictionText) {
      return;
    }
    const summary =
      ticketRun && typeof ticketRun.friction_summary === "string"
        ? ticketRun.friction_summary.trim()
        : "";
    if (!summary) {
      els.bossCrewFriction.className = "crew-friction hidden";
      els.bossCrewFriction.setAttribute("role", "status");
      els.bossCrewFrictionLabel.textContent = "";
      els.bossCrewFrictionText.textContent = "";
      return;
    }

    const isDanger = ticketRun.status === "failed";
    els.bossCrewFriction.className = `crew-friction ${isDanger ? "is-danger" : "is-warn"}`;
    els.bossCrewFriction.setAttribute("role", isDanger ? "alert" : "status");
    const labelText = isDanger
      ? summary.startsWith("Escalated")
        ? "✕ Escalated"
        : "✕ Aborted"
      : "⚠ Fix Loop";
    els.bossCrewFrictionLabel.textContent = labelText;
    els.bossCrewFrictionText.textContent = summary;
  }

  function syncBossCrewNotice(detail) {
    if (!els.bossCrewNotice) {
      return;
    }
    if (!detail || detail.id === null || detail.id === undefined) {
      setNotice(els.bossCrewNotice, null);
      return;
    }
    if (
      state.selectedBossTicketId !== null &&
      String(detail.id) !== String(state.selectedBossTicketId)
    ) {
      return;
    }
    const noticeEntry = state.bossCrewNotices[String(detail.id)];
    if (noticeEntry && noticeEntry.message) {
      setNotice(els.bossCrewNotice, noticeEntry.message, Boolean(noticeEntry.isDanger));
    } else {
      setNotice(els.bossCrewNotice, null);
    }
  }

  function renderBossComposerPreview() {
    if (!els.bossDialoguePreview) {
      return;
    }
    clearNode(els.bossDialoguePreview);
    const draft = els.bossDialogueInput ? els.bossDialogueInput.value : "";
    els.bossDialoguePreview.appendChild(
      renderMarkdownToFragment(draft, "Nothing to preview yet.")
    );
  }

  function setBossComposerMode(mode) {
    const resolved = mode === "preview" ? "preview" : "write";
    state.bossComposerMode = resolved;
    const isPreview = resolved === "preview";

    if (els.bossDialogueModeWrite) {
      els.bossDialogueModeWrite.classList.toggle("is-active", !isPreview);
      els.bossDialogueModeWrite.setAttribute("aria-pressed", String(!isPreview));
    }
    if (els.bossDialogueModePreview) {
      els.bossDialogueModePreview.classList.toggle("is-active", isPreview);
      els.bossDialogueModePreview.setAttribute("aria-pressed", String(isPreview));
    }
    if (els.bossDialogueInput) {
      els.bossDialogueInput.classList.toggle("hidden", isPreview);
    }
    if (els.bossDialoguePreview) {
      els.bossDialoguePreview.classList.toggle("hidden", !isPreview);
      if (isPreview) {
        renderBossComposerPreview();
      }
    }
  }

  function setBossStartCrewButtonVariant(isCompletedQuiet) {
    if (!els.bossStartCrewBtn) {
      return;
    }
    if (isCompletedQuiet) {
      els.bossStartCrewBtn.classList.remove("btn-primary");
      els.bossStartCrewBtn.classList.add("btn-secondary");
    } else {
      els.bossStartCrewBtn.classList.add("btn-primary");
      els.bossStartCrewBtn.classList.remove("btn-secondary");
    }
  }

  function renderBossCrewControls(detail) {
    if (!els.bossStartCrewBtn || !els.bossCrewStatusBadge) {
      return;
    }
    if (!detail) {
      setBossStartCrewButtonVariant(false);
      els.bossStartCrewBtn.disabled = true;
      els.bossStartCrewBtn.textContent = "Start Crew";
      setBadge(els.bossCrewStatusBadge, "Ready", "neutral");
      els.bossCrewStatusBadge.removeAttribute("title");
      syncBossCrewNotice(null);
      renderBossCrewStepper(null);
      renderBossCrewFriction(null);
      if (els.bossCrewLogBox) {
        els.bossCrewLogBox.classList.add("hidden");
      }
      return;
    }

    syncBossCrewNotice(detail);

    const ticketRun = findLatestCrewRunForTicket(detail.id);
    const activeProjectRun = findActiveCrewRunForProject(detail.project);
    const isThisRunning = Boolean(ticketRun && ticketRun.status === "running");
    const isOtherRunning = Boolean(activeProjectRun && activeProjectRun.ticket_id !== detail.id);
    const isDone = String(detail.status || "").trim().toLowerCase() === "done";

    if (isThisRunning) {
      setBossStartCrewButtonVariant(false);
      els.bossStartCrewBtn.disabled = true;
      els.bossStartCrewBtn.textContent = "Crew Running…";
      els.bossCrewStatusBadge.textContent = formatCrewLiveActorLabel(ticketRun);
      els.bossCrewStatusBadge.className = "badge badge-info is-live-running";
      const liveTitle = formatCrewRunLiveTooltip(ticketRun);
      if (liveTitle) {
        els.bossCrewStatusBadge.title = liveTitle;
      } else {
        els.bossCrewStatusBadge.removeAttribute("title");
      }
    } else if (isOtherRunning) {
      setBossStartCrewButtonVariant(false);
      els.bossStartCrewBtn.disabled = true;
      els.bossStartCrewBtn.textContent = "Project Busy";
      setBadge(
        els.bossCrewStatusBadge,
        `Busy on ${activeProjectRun.ticket_key}`,
        "warn"
      );
      els.bossCrewStatusBadge.removeAttribute("title");
    } else if (isDone) {
      setBossStartCrewButtonVariant(true);
      els.bossStartCrewBtn.disabled = true;
      els.bossStartCrewBtn.textContent = "Completed";
      if (ticketRun && ticketRun.status === "succeeded") {
        setBadge(els.bossCrewStatusBadge, "Shipped (exit 0)", "ok");
      } else {
        setBadge(els.bossCrewStatusBadge, "Ticket Done", "ok");
      }
      els.bossCrewStatusBadge.removeAttribute("title");
    } else {
      setBossStartCrewButtonVariant(false);
      els.bossStartCrewBtn.disabled = false;
      els.bossStartCrewBtn.textContent = "Start Crew";
      if (ticketRun && ticketRun.status === "failed") {
        setBadge(
          els.bossCrewStatusBadge,
          `Last run failed (exit ${ticketRun.exit_code ?? "?"})`,
          "danger"
        );
      } else if (ticketRun && ticketRun.status === "succeeded") {
        setBadge(els.bossCrewStatusBadge, "Last run succeeded", "ok");
      } else {
        setBadge(els.bossCrewStatusBadge, "Ready", "neutral");
      }
      els.bossCrewStatusBadge.removeAttribute("title");
    }

    renderBossCrewStepper(ticketRun);
    renderBossCrewFriction(ticketRun);

    if (els.bossCrewLogBox && els.bossCrewLogTail && els.bossCrewLogMeta) {
      const displayRun = ticketRun || activeProjectRun;
      if (displayRun) {
        els.bossCrewLogBox.classList.remove("hidden");
        const metaParts = [
          displayRun.ticket_key,
          displayRun.status.toUpperCase(),
          displayRun.pid ? `PID ${displayRun.pid}` : null,
          `Started ${formatTimestamp(displayRun.started_at)}`,
        ].filter(Boolean);
        els.bossCrewLogMeta.textContent = metaParts.join(" · ");
        els.bossCrewLogTail.textContent =
          displayRun.log_tail && displayRun.log_tail.trim()
            ? displayRun.log_tail
            : "Crew launched — waiting for log output…";

        if (els.bossCrewLogDetails) {
          const ticketIdKey = String(detail.id);
          const savedOpen = state.bossCrewLogExpanded[ticketIdKey];
          const shouldOpen = savedOpen !== undefined ? Boolean(savedOpen) : false;
          els.bossCrewLogDetails.dataset.ticketId = ticketIdKey;
          if (els.bossCrewLogDetails.open !== shouldOpen) {
            els.bossCrewLogDetails.dataset.programmaticOpen = String(shouldOpen);
            els.bossCrewLogDetails.open = shouldOpen;
          }
        }
        els.bossCrewLogTail.scrollTop = els.bossCrewLogTail.scrollHeight;
      } else {
        els.bossCrewLogBox.classList.add("hidden");
      }
    }
  }

  function renderCrewRuns(crewPayload) {
    if (!crewPayload) {
      return;
    }
    state.latestCrew = crewPayload;
    if (state.latestTickets) {
      renderBossTicketList(state.latestTickets);
    }
    if (
      state.selectedBossTicketDetail &&
      String(state.selectedBossTicketDetail.id) === String(state.selectedBossTicketId)
    ) {
      renderBossCrewControls(state.selectedBossTicketDetail);
    }
  }

  async function handleStartCrewClick() {
    if (
      !state.selectedBossTicketDetail ||
      String(state.selectedBossTicketDetail.id) !== String(state.selectedBossTicketId)
    ) {
      return;
    }
    const detail = state.selectedBossTicketDetail;
    const ticketIdKey = String(detail.id);
    delete state.bossCrewNotices[ticketIdKey];
    syncBossCrewNotice(detail);
    setBossStartCrewButtonVariant(false);
    els.bossStartCrewBtn.disabled = true;
    els.bossStartCrewBtn.textContent = "Starting…";

    try {
      const response = await fetch(
        `/api/tickets/${encodeURIComponent(ticketIdKey)}/start-crew`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
          },
          body: JSON.stringify({
            skip_ui: Boolean(els.bossCrewSkipUi && els.bossCrewSkipUi.checked),
          }),
        }
      );
      let body = null;
      try {
        body = await response.json();
      } catch {
        body = null;
      }
      if (!response.ok) {
        const errMsg =
          body && typeof body.detail === "string"
            ? body.detail
            : `Failed to start crew (HTTP ${response.status})`;
        throw new Error(errMsg);
      }

      const existingRuns =
        state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
      state.latestCrew = {
        status: "ok",
        error: null,
        active_projects: Array.from(
          new Set([...(state.latestCrew?.active_projects || []), body.project])
        ).sort(),
        runs: [body, ...existingRuns],
      };

      state.bossCrewNotices[ticketIdKey] = {
        message: `Launched nostromo-crew for ${body.ticket_key} (PID ${body.pid ?? "?"}). Output refreshes automatically.`,
        isDanger: false,
      };
      if (state.latestTickets) {
        renderBossTicketList(state.latestTickets);
      }
      if (
        state.selectedBossTicketDetail &&
        String(state.selectedBossTicketDetail.id) === String(state.selectedBossTicketId)
      ) {
        renderBossCrewControls(state.selectedBossTicketDetail);
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to start agent crew";
      state.bossCrewNotices[ticketIdKey] = {
        message,
        isDanger: true,
      };
      if (
        state.selectedBossTicketDetail &&
        String(state.selectedBossTicketDetail.id) === String(state.selectedBossTicketId)
      ) {
        renderBossCrewControls(state.selectedBossTicketDetail);
      }
    }
  }

  function renderBossTicketDetail(detail) {
    if (!els.bossDialogueDetail || !els.bossDialogueEmpty) {
      return;
    }
    if (!detail) {
      els.bossDialogueDetail.classList.add("hidden");
      els.bossDialogueEmpty.classList.remove("hidden");
      renderBossCrewControls(null);
      return;
    }

    els.bossDialogueEmpty.classList.add("hidden");
    els.bossDialogueDetail.classList.remove("hidden");
    setNotice(els.bossDialogueError, null);
    renderBossCrewControls(detail);

    els.bossTicketKey.textContent = detail.ticket_key;
    els.bossTicketProject.textContent = detail.project;
    els.bossTicketType.textContent = formatTicketTypeLabel(detail.type);
    setBadge(
      els.bossTicketStatus,
      formatTicketStatusLabel(detail.status),
      ticketStatusVariant(detail.status)
    );
    els.bossTicketTitle.textContent = detail.title;

    clearNode(els.bossTicketBranchRow);
    const branchParts = [];
    if (detail.branch) {
      branchParts.push(`branch: ${detail.branch}`);
    }
    if (detail.commit_hash) {
      branchParts.push(`commit: ${detail.commit_hash}`);
    }
    if (branchParts.length > 0) {
      els.bossTicketBranchRow.classList.remove("hidden");
      els.bossTicketBranchRow.textContent = branchParts.join(" · ");
    } else {
      els.bossTicketBranchRow.classList.add("hidden");
    }

    applyClampToMarkdownElement(els.bossTicketDescription, els.bossTicketDescriptionActions, {
      text: detail.description,
      fallback: "No initial description provided by the ticket author.",
      clampClass: "md-clamped-desc",
      maxLines: DESC_CLAMP_3_LINES,
      maxChars: DESC_CLAMP_3_CHARS,
      key: `ticket-desc|${detail.id}`,
    });

    const allEntries = Array.isArray(detail.context) ? detail.context : [];
    const dialogueEntries = allEntries.filter(
      (entry) => entry.kind === "comment" && (entry.role === "boss" || entry.role === "user")
    );
    const visibleEntries =
      state.bossDialogueMode === "chat" ? dialogueEntries : allEntries;

    if (els.bossDialogueModeChat) {
      const isChat = state.bossDialogueMode === "chat";
      els.bossDialogueModeChat.classList.toggle("is-active", isChat);
      els.bossDialogueModeChat.setAttribute("aria-pressed", String(isChat));
    }
    if (els.bossDialogueModeAll) {
      const isAll = state.bossDialogueMode === "all";
      els.bossDialogueModeAll.classList.toggle("is-active", isAll);
      els.bossDialogueModeAll.setAttribute("aria-pressed", String(isAll));
    }
    if (els.bossDialogueHeading) {
      els.bossDialogueHeading.textContent =
        state.bossDialogueMode === "all"
          ? "Full Ticket Timeline"
          : "Boss ↔ Ticket Author Dialogue";
    }

    els.bossDialogueCount.textContent =
      state.bossDialogueMode === "chat"
        ? `${dialogueEntries.length} dialogue (${allEntries.length} total)`
        : `${allEntries.length} timeline entries`;

    if (els.bossDialogueDisclosureBar) {
      clearNode(els.bossDialogueDisclosureBar);
      els.bossDialogueDisclosureBar.classList.add("hidden");
    }

    clearNode(els.bossDialogueThread);
    if (visibleEntries.length === 0) {
      const emptyLi = el("li", "workload-idle-strip");
      emptyLi.textContent =
        state.bossDialogueMode === "chat"
          ? "No Boss ↔ Author dialogue yet — ask the author about the reasoning below."
          : "No timeline entries recorded yet.";
      els.bossDialogueThread.appendChild(emptyLi);
      return;
    }

    const threadExpanded = Boolean(state.bossThreadExpanded[detail.id]);
    const startIdx =
      !threadExpanded && visibleEntries.length > DEFAULT_BOSS_DIALOGUE_LIMIT
        ? visibleEntries.length - DEFAULT_BOSS_DIALOGUE_LIMIT
        : 0;
    const shownEntries = visibleEntries.slice(startIdx);

    if (els.bossDialogueDisclosureBar && visibleEntries.length > DEFAULT_BOSS_DIALOGUE_LIMIT) {
      els.bossDialogueDisclosureBar.classList.remove("hidden");
      els.bossDialogueDisclosureBar.appendChild(
        el(
          "span",
          "panel-meta mono",
          threadExpanded
            ? `Showing all ${visibleEntries.length} entries`
            : `Showing latest ${shownEntries.length} of ${visibleEntries.length} entries`
        )
      );
      const threadToggleBtn = el(
        "button",
        "btn-secondary btn-disclosure",
        threadExpanded ? `Show latest ${DEFAULT_BOSS_DIALOGUE_LIMIT}` : `Show all ${visibleEntries.length} entries`
      );
      threadToggleBtn.type = "button";
      threadToggleBtn.setAttribute("aria-expanded", String(threadExpanded));
      threadToggleBtn.addEventListener("click", () => {
        state.bossThreadExpanded[detail.id] = !state.bossThreadExpanded[detail.id];
        if (state.selectedBossTicketDetail) {
          renderBossTicketDetail(state.selectedBossTicketDetail);
        }
      });
      els.bossDialogueDisclosureBar.appendChild(threadToggleBtn);
    }

    for (let i = 0; i < shownEntries.length; i += 1) {
      const entry = shownEntries[i];
      const origIdx = startIdx + i;
      const roleClass =
        entry.role === "boss" ? "is-boss" : entry.role === "user" ? "is-user" : "";
      const li = el("li", `boss-dialogue-msg ${roleClass}`.trim());

      const hdr = el("div", "boss-dialogue-msg-header");
      const leftMeta = el("div", "boss-dialogue-meta-group");
      const roleVariant =
        entry.role === "boss" ? "info" : entry.role === "user" ? "ok" : "neutral";
      const roleLabel = formatActorRoleLabel(entry.role);
      leftMeta.appendChild(el("span", `badge badge-${roleVariant}`, roleLabel));

      const kindLabel = formatTimelineKindLabel(entry.kind);
      const detailMetaParts = [kindLabel, entry.artifact_path].filter(Boolean);
      if (detailMetaParts.length > 0) {
        leftMeta.appendChild(el("span", "panel-meta mono", detailMetaParts.join(" · ")));
      }
      hdr.appendChild(leftMeta);
      hdr.appendChild(el("span", "panel-meta mono", formatTimestamp(entry.created_at)));

      const isStatusChange =
        String(entry.kind || "").trim().toLowerCase() === "status_change";
      const displayContent = isStatusChange
        ? formatStatusChangeContent(entry.content)
        : entry.content;

      li.appendChild(hdr);
      li.appendChild(
        createClampableMarkdown({
          text: displayContent,
          fallback: "—",
          clampClass: "md-clamped-msg",
          maxLines: MSG_CLAMP_4_LINES,
          maxChars: MSG_CLAMP_4_CHARS,
          key: `ticket-msg|${detail.id}|${entry.id ?? origIdx}|${entry.created_at || ""}`,
          bodyClass: "boss-dialogue-msg-body",
          noteIdPrefix: "boss-msg",
        })
      );
      els.bossDialogueThread.appendChild(li);
    }
  }

  async function selectBossTicket(ticketId) {
    const isTicketSwitch =
      state.selectedBossTicketId === null ||
      String(state.selectedBossTicketId) !== String(ticketId);
    state.bossTicketRequestSeq += 1;
    const requestSeq = state.bossTicketRequestSeq;
    state.selectedBossTicketId = ticketId;

    if (isTicketSwitch) {
      state.selectedBossTicketDetail = null;
      setBossComposerMode("write");
      syncBossCrewNotice({ id: ticketId });
    }
    if (state.latestTickets) {
      renderBossTicketList(state.latestTickets);
    }
    setNotice(els.bossDialogueError, null);
    try {
      const response = await fetch(`/api/tickets/${encodeURIComponent(String(ticketId))}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error(`Failed to load ticket ${ticketId} (HTTP ${response.status})`);
      }
      const detail = await response.json();
      if (
        requestSeq !== state.bossTicketRequestSeq ||
        String(state.selectedBossTicketId) !== String(ticketId)
      ) {
        return;
      }
      state.selectedBossTicketDetail = detail;
      renderBossTicketDetail(detail);
    } catch (err) {
      if (
        requestSeq !== state.bossTicketRequestSeq ||
        String(state.selectedBossTicketId) !== String(ticketId)
      ) {
        return;
      }
      const message = err instanceof Error ? err.message : "Failed to load ticket details";
      setNotice(els.bossDialogueError, message, true);
    }
  }

  function renderBossTicketList(ticketsPayload) {
    if (!els.bossTicketList || !els.bossTicketsStatusBar) {
      return;
    }
    const allTickets = Array.isArray(ticketsPayload.tickets) ? ticketsPayload.tickets : [];
    const byStatus = ticketsPayload.by_status || {};

    clearNode(els.bossTicketsStatusBar);
    const statusChoices = [
      { key: "", label: `All (${ticketsPayload.total || 0})` },
      { key: "open", label: `${formatTicketStatusLabel("open")} (${byStatus.open || 0})` },
      {
        key: "in_progress",
        label: `${formatTicketStatusLabel("in_progress")} (${byStatus.in_progress || 0})`,
      },
      {
        key: "in_review",
        label: `${formatTicketStatusLabel("in_review")} (${byStatus.in_review || 0})`,
      },
      {
        key: "blocked",
        label: `${formatTicketStatusLabel("blocked")} (${byStatus.blocked || 0})`,
      },
      { key: "done", label: `${formatTicketStatusLabel("done")} (${byStatus.done || 0})` },
    ];
    for (const item of statusChoices) {
      const isSelected = state.bossTicketStatusFilter === item.key;
      const btn = el(
        "button",
        `artifact-project-btn${isSelected ? " is-active" : ""}`,
        item.label
      );
      btn.type = "button";
      btn.setAttribute("data-status", item.key);
      btn.setAttribute("aria-pressed", String(isSelected));
      btn.addEventListener("click", () => {
        state.bossTicketStatusFilter = item.key;
        renderBossTicketList(ticketsPayload);
      });
      els.bossTicketsStatusBar.appendChild(btn);
    }

    const filtered = state.bossTicketStatusFilter
      ? allTickets.filter((t) => t.status === state.bossTicketStatusFilter)
      : allTickets;

    clearNode(els.bossTicketList);
    if (els.bossTicketListDisclosure) {
      clearNode(els.bossTicketListDisclosure);
      els.bossTicketListDisclosure.classList.add("hidden");
    }

    if (filtered.length === 0) {
      const empty = el("div", "empty-state");
      empty.appendChild(el("span", "badge badge-neutral", "Empty"));
      empty.appendChild(
        el(
          "span",
          "empty-state-title",
          ticketsPayload.status === "unavailable"
            ? "Ticket service is currently offline."
            : "No tickets match this status filter."
        )
      );
      els.bossTicketList.appendChild(empty);
      return;
    }

    const ticketsExpanded = Boolean(state.bossTicketsExpanded);
    const visibleTickets = ticketsExpanded
      ? filtered
      : filtered.slice(0, DEFAULT_BOSS_TICKETS_LIMIT);

    for (const ticket of visibleTickets) {
      const isSelected = state.selectedBossTicketId === ticket.id;
      const card = el("button", `boss-ticket-card${isSelected ? " is-selected" : ""}`);
      card.type = "button";
      card.setAttribute("role", "listitem");

      const top = el("div", "boss-ticket-card-top");
      const leftMeta = el("div", "boss-dialogue-meta-group");
      leftMeta.appendChild(el("span", "badge badge-info mono", ticket.ticket_key));
      leftMeta.appendChild(
        el(
          "span",
          "boss-ticket-card-meta mono",
          `${ticket.project} · ${formatTicketTypeLabel(ticket.type)}`
        )
      );
      top.appendChild(leftMeta);

      const rightBadges = el("div", "workspace-badges");
      const activeRun = findLatestCrewRunForTicket(ticket.id);
      if (activeRun && activeRun.status === "running") {
        const livePill = el(
          "span",
          "badge badge-info is-live-running",
          formatCrewLiveActorLabel(activeRun)
        );
        const liveTitle = formatCrewRunLiveTooltip(activeRun);
        if (liveTitle) {
          livePill.title = liveTitle;
        }
        rightBadges.appendChild(livePill);
      }
      rightBadges.appendChild(
        el(
          "span",
          `badge badge-${ticketStatusVariant(ticket.status)}`,
          formatTicketStatusLabel(ticket.status)
        )
      );
      top.appendChild(rightBadges);

      card.appendChild(top);
      card.appendChild(el("p", "boss-ticket-card-title", ticket.title));
      if (ticket.branch) {
        const branchEl = el("span", "boss-ticket-card-branch mono", ticket.branch);
        branchEl.title = ticket.branch;
        card.appendChild(branchEl);
      }
      card.addEventListener("click", () => {
        void selectBossTicket(ticket.id);
      });
      els.bossTicketList.appendChild(card);
    }

    if (els.bossTicketListDisclosure && filtered.length > DEFAULT_BOSS_TICKETS_LIMIT) {
      els.bossTicketListDisclosure.classList.remove("hidden");
      els.bossTicketListDisclosure.appendChild(
        el(
          "span",
          "panel-meta mono",
          `Showing ${visibleTickets.length} of ${filtered.length} tickets`
        )
      );
      const toggleBtn = el(
        "button",
        "btn-secondary btn-disclosure",
        ticketsExpanded ? "Show fewer" : `Show all ${filtered.length} tickets`
      );
      toggleBtn.type = "button";
      toggleBtn.setAttribute("aria-expanded", String(ticketsExpanded));
      toggleBtn.addEventListener("click", () => {
        state.bossTicketsExpanded = !state.bossTicketsExpanded;
        if (state.latestTickets) {
          renderBossTicketList(state.latestTickets);
        }
      });
      els.bossTicketListDisclosure.appendChild(toggleBtn);
    }
  }

  function renderBossTicketsOverview(ticketsPayload) {
    if (!ticketsPayload || !els.bossTicketsStatusBadge) {
      return;
    }
    state.latestTickets = ticketsPayload;
    const statusInfo = collectorStatusMeta(ticketsPayload.status);
    setBadge(els.bossTicketsStatusBadge, statusInfo.label, statusInfo.variant);
    const byStatus = ticketsPayload.by_status || {};
    els.bossTicketsSummary.textContent = `${ticketsPayload.total} tickets · ${byStatus.open || 0} open · ${byStatus.in_progress || 0} in progress · ${byStatus.done || 0} done`;
    setNotice(
      els.bossTicketsNotice,
      ticketsPayload.error,
      ticketsPayload.status === "unavailable"
    );

    renderBossTicketList(ticketsPayload);

    const allTickets = Array.isArray(ticketsPayload.tickets) ? ticketsPayload.tickets : [];
    if (allTickets.length === 0) {
      state.bossTicketRequestSeq += 1;
      state.selectedBossTicketId = null;
      state.selectedBossTicketDetail = null;
      renderBossTicketDetail(null);
      return;
    }

    const stillExists = allTickets.some((t) => t.id === state.selectedBossTicketId);
    if (!stillExists) {
      const preferred = allTickets.find((t) => t.status === "open") || allTickets[0];
      void selectBossTicket(preferred.id);
    } else if (state.activeTab === "boss" && state.selectedBossTicketId !== null) {
      void selectBossTicket(state.selectedBossTicketId);
    }
  }

  async function handleBossDialogueSubmit(event) {
    event.preventDefault();
    if (
      !state.selectedBossTicketDetail ||
      String(state.selectedBossTicketDetail.id) !== String(state.selectedBossTicketId)
    ) {
      return;
    }
    setNotice(els.bossDialogueError, null);
    const content = els.bossDialogueInput.value;
    if (!content.trim()) {
      setNotice(els.bossDialogueError, "Dialogue message cannot be empty.", true);
      setBossComposerMode("write");
      els.bossDialogueInput.focus();
      return;
    }
    const targetTicketId = String(state.selectedBossTicketDetail.id);
    const role = els.bossDialogueRole.value === "user" ? "user" : "boss";
    els.bossDialogueSubmitBtn.disabled = true;
    try {
      const response = await fetch(
        `/api/tickets/${encodeURIComponent(targetTicketId)}/dialogue`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
          },
          body: JSON.stringify({ role, content }),
        }
      );
      if (!response.ok) {
        throw new Error(`Failed to send dialogue message (HTTP ${response.status})`);
      }
      const entry = await response.json();
      if (
        !state.selectedBossTicketDetail ||
        String(state.selectedBossTicketDetail.id) !== targetTicketId
      ) {
        return;
      }
      els.bossDialogueInput.value = "";
      setBossComposerMode("write");
      state.selectedBossTicketDetail = {
        ...state.selectedBossTicketDetail,
        updated_at: entry.created_at,
        context: [...(state.selectedBossTicketDetail.context || []), entry],
      };
      renderBossTicketDetail(state.selectedBossTicketDetail);
    } catch (err) {
      if (String(state.selectedBossTicketId) !== targetTicketId) {
        return;
      }
      const message = err instanceof Error ? err.message : "Failed to post dialogue message";
      setNotice(els.bossDialogueError, message, true);
    } finally {
      els.bossDialogueSubmitBtn.disabled = false;
    }
  }

  function setActiveTab(tabId, { focusTab = false, updateHash = true } = {}) {
    const resolved = VALID_TABS.has(tabId) ? tabId : "overview";
    state.activeTab = resolved;

    for (const btn of els.tabButtons) {
      const isSelected = btn.dataset.tab === resolved;
      btn.classList.toggle("is-active", isSelected);
      btn.setAttribute("aria-selected", String(isSelected));
      btn.tabIndex = isSelected ? 0 : -1;
      if (isSelected && focusTab) {
        btn.focus();
      }
    }

    for (const [id, panel] of Object.entries(els.tabPanels)) {
      if (!panel) {
        continue;
      }
      const isVisible = id === resolved;
      panel.classList.toggle("hidden", !isVisible);
      panel.hidden = !isVisible;
    }

    if (updateHash && window.location.hash !== `#${resolved}`) {
      window.history.replaceState(null, "", `#${resolved}`);
    }
  }

  function resolveInitialTabFromHash() {
    const rawHash = window.location.hash.replace(/^#/, "").trim().toLowerCase();
    return VALID_TABS.has(rawHash) ? rawHash : "overview";
  }

  function updateOverallHealth(dashboard) {
    const statuses = [
      dashboard.metrics.status,
      dashboard.workspaces.status,
      dashboard.telemetry.status,
      dashboard.workloads.status,
    ];
    if (dashboard.agents && dashboard.agents.status) {
      statuses.push(dashboard.agents.status);
    }
    if (statuses.every((s) => s === "ok")) {
      setBadge(els.overallHealthBadge, "Healthy", "ok");
    } else if (statuses.every((s) => s === "unavailable")) {
      setBadge(els.overallHealthBadge, "Unavailable", "danger");
    } else {
      setBadge(els.overallHealthBadge, "Degraded", "warn");
    }
  }

  function buildTelemetryQuery() {
    const params = new URLSearchParams();
    if (state.filters.project) {
      params.set("project", state.filters.project);
    }
    if (state.filters.role) {
      params.set("role", state.filters.role);
    }
    if (state.filters.status) {
      params.set("status", state.filters.status);
    }
    const qs = params.toString();
    return qs ? `?${qs}` : "";
  }

  async function refreshDashboard() {
    if (state.isRefreshing) {
      return;
    }
    state.isRefreshing = true;
    els.refreshBtn.disabled = true;
    els.refreshBtn.classList.add("is-refreshing");

    try {
      const response = await fetch(`/api/dashboard${buildTelemetryQuery()}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error(`Dashboard request failed with HTTP ${response.status}`);
      }
      const data = await response.json();

      setNotice(els.globalErrorBanner, null);
      els.lastUpdated.textContent = formatTimestamp(data.generated_at);
      els.lastUpdated.setAttribute("datetime", data.generated_at || "");

      updateOverallHealth(data);
      renderMetrics(data.metrics);
      renderWorkspaces(data.workspaces);
      renderTelemetry(data.telemetry);
      renderWorkloads(data.workloads);
      renderAgents(data.agents);
      renderCrewRuns(data.crew);
      renderBossTicketsOverview(data.tickets);
      renderFooter(data);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to refresh dashboard data";
      setNotice(els.globalErrorBanner, message, true);
      setBadge(els.overallHealthBadge, "Unavailable", "danger");
      if (els.footerGitCommit && els.footerGitCommit.textContent === "—") {
        els.footerGitCommit.textContent = "N/A";
      }
      if (els.footerHostUptime && els.footerHostUptime.textContent === "—") {
        els.footerHostUptime.textContent = "N/A";
      }
    } finally {
      state.isRefreshing = false;
      els.refreshBtn.disabled = false;
      els.refreshBtn.classList.remove("is-refreshing");
    }
  }

  async function refreshTelemetryOnly() {
    try {
      const response = await fetch(`/api/telemetry${buildTelemetryQuery()}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error(`Telemetry filter request failed with HTTP ${response.status}`);
      }
      const telemetry = await response.json();
      setNotice(els.globalErrorBanner, null);
      renderTelemetry(telemetry);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to filter telemetry";
      setNotice(els.globalErrorBanner, message, true);
    }
  }

  function stopAutoRefresh() {
    if (state.refreshTimerId !== null) {
      window.clearInterval(state.refreshTimerId);
      state.refreshTimerId = null;
    }
  }

  function syncLiveRefreshUi() {
    const isLive = Boolean(state.autoRefreshEnabled && state.intervalSeconds > 0);
    const resumeSeconds =
      state.lastActiveIntervalSeconds > 0 ? state.lastActiveIntervalSeconds : 15;

    if (els.liveRefreshPill) {
      els.liveRefreshPill.classList.toggle("is-live", isLive);
      els.liveRefreshPill.classList.toggle("is-paused", !isLive);
    }
    if (els.liveRefreshToggle) {
      els.liveRefreshToggle.setAttribute("aria-pressed", isLive ? "true" : "false");
      els.liveRefreshToggle.title = isLive
        ? "Pause auto-refresh"
        : `Resume auto-refresh (${resumeSeconds}s)`;
    }
    if (els.liveRefreshLabel) {
      els.liveRefreshLabel.textContent = isLive ? "Live" : "Paused";
    }
    if (els.refreshInterval) {
      els.refreshInterval.value = isLive ? String(state.intervalSeconds) : "0";
    }
  }

  function applyAutoRefreshSchedule() {
    syncLiveRefreshUi();
    stopAutoRefresh();
    if (state.autoRefreshEnabled && state.intervalSeconds > 0) {
      state.refreshTimerId = window.setInterval(() => {
        void refreshDashboard();
      }, state.intervalSeconds * 1000);
    }
  }

  function toggleLiveRefresh() {
    if (state.autoRefreshEnabled && state.intervalSeconds > 0) {
      state.lastActiveIntervalSeconds = state.intervalSeconds;
      state.autoRefreshEnabled = false;
      state.intervalSeconds = 0;
    } else {
      const resumeSeconds =
        state.lastActiveIntervalSeconds > 0 ? state.lastActiveIntervalSeconds : 15;
      state.intervalSeconds = resumeSeconds;
      state.lastActiveIntervalSeconds = resumeSeconds;
      state.autoRefreshEnabled = true;
    }
    applyAutoRefreshSchedule();
  }

  function setRefreshIntervalSeconds(rawSeconds) {
    const seconds = Number(rawSeconds);
    if (Number.isFinite(seconds) && seconds > 0) {
      state.intervalSeconds = seconds;
      state.lastActiveIntervalSeconds = seconds;
      state.autoRefreshEnabled = true;
    } else {
      if (state.intervalSeconds > 0) {
        state.lastActiveIntervalSeconds = state.intervalSeconds;
      } else if (state.lastActiveIntervalSeconds <= 0) {
        state.lastActiveIntervalSeconds = 15;
      }
      state.intervalSeconds = 0;
      state.autoRefreshEnabled = false;
    }
    applyAutoRefreshSchedule();
  }

  function isEditableElement(node) {
    if (!node || typeof node !== "object") {
      return false;
    }
    const element = node.nodeType === 1 ? node : node.parentElement;
    if (!element || element.nodeType !== 1) {
      return false;
    }
    const tagName = typeof element.tagName === "string" ? element.tagName.toUpperCase() : "";
    if (tagName === "INPUT" || tagName === "SELECT" || tagName === "TEXTAREA") {
      return true;
    }
    if (typeof element.closest === "function" && element.closest("input, select, textarea")) {
      return true;
    }
    return element.isContentEditable === true;
  }

  function handleGlobalKeydown(event) {
    if (
      !event ||
      event.defaultPrevented ||
      event.isComposing ||
      event.keyCode === 229 ||
      event.repeat ||
      event.ctrlKey ||
      event.metaKey ||
      event.altKey
    ) {
      return;
    }
    if (typeof event.key !== "string" || event.key.toLowerCase() !== "r") {
      return;
    }
    if (isEditableElement(event.target) || isEditableElement(document.activeElement)) {
      return;
    }
    if (!els.refreshBtn || els.refreshBtn.disabled || state.isRefreshing) {
      return;
    }
    event.preventDefault();
    els.refreshBtn.click();
  }

  function bindEvents() {
    els.tabButtons.forEach((btn, idx) => {
      btn.addEventListener("click", () => {
        setActiveTab(btn.dataset.tab || "overview");
      });

      btn.addEventListener("keydown", (event) => {
        const total = els.tabButtons.length;
        let nextIdx = null;
        if (event.key === "ArrowRight") {
          nextIdx = (idx + 1) % total;
        } else if (event.key === "ArrowLeft") {
          nextIdx = (idx - 1 + total) % total;
        } else if (event.key === "Home") {
          nextIdx = 0;
        } else if (event.key === "End") {
          nextIdx = total - 1;
        }
        if (nextIdx !== null) {
          event.preventDefault();
          const targetTab = els.tabButtons[nextIdx];
          setActiveTab(targetTab.dataset.tab || "overview", { focusTab: true });
        }
      });
    });

    window.addEventListener("hashchange", () => {
      setActiveTab(resolveInitialTabFromHash(), { updateHash: false });
    });

    if (els.bossDialogueModeChat) {
      els.bossDialogueModeChat.addEventListener("click", () => {
        state.bossDialogueMode = "chat";
        if (state.selectedBossTicketDetail) {
          renderBossTicketDetail(state.selectedBossTicketDetail);
        }
      });
    }
    if (els.bossDialogueModeAll) {
      els.bossDialogueModeAll.addEventListener("click", () => {
        state.bossDialogueMode = "all";
        if (state.selectedBossTicketDetail) {
          renderBossTicketDetail(state.selectedBossTicketDetail);
        }
      });
    }
    if (els.bossAskReasoningBtn) {
      els.bossAskReasoningBtn.addEventListener("click", () => {
        if (els.bossDialogueRole) {
          els.bossDialogueRole.value = "boss";
        }
        const key = state.selectedBossTicketDetail
          ? state.selectedBossTicketDetail.ticket_key
          : "this ticket";
        els.bossDialogueInput.value = `Reasoning check for ${key}: What motivated this ticket, and what outcome do you expect?`;
        setBossComposerMode("write");
        els.bossDialogueInput.focus();
      });
    }
    if (els.bossDialogueModeWrite) {
      els.bossDialogueModeWrite.addEventListener("click", () => {
        setBossComposerMode("write");
        if (els.bossDialogueInput) {
          els.bossDialogueInput.focus();
        }
      });
    }
    if (els.bossDialogueModePreview) {
      els.bossDialogueModePreview.addEventListener("click", () => {
        setBossComposerMode("preview");
      });
    }
    if (els.bossStartCrewBtn) {
      els.bossStartCrewBtn.addEventListener("click", () => {
        void handleStartCrewClick();
      });
    }
    if (els.bossDialogueForm) {
      els.bossDialogueForm.addEventListener("submit", (event) => {
        void handleBossDialogueSubmit(event);
      });
    }
    if (els.bossAgentDetails) {
      els.bossAgentDetails.open = Boolean(state.bossAgentCoreExpanded);
      els.bossAgentDetails.addEventListener("toggle", () => {
        state.bossAgentCoreExpanded = els.bossAgentDetails.open;
      });
    }
    if (els.bossCrewLogDetails) {
      els.bossCrewLogDetails.addEventListener("toggle", () => {
        const expectedProgrammatic = els.bossCrewLogDetails.dataset.programmaticOpen;
        delete els.bossCrewLogDetails.dataset.programmaticOpen;
        if (expectedProgrammatic === String(els.bossCrewLogDetails.open)) {
          return;
        }
        const ticketIdKey =
          els.bossCrewLogDetails.dataset.ticketId ||
          (state.selectedBossTicketId !== null ? String(state.selectedBossTicketId) : "");
        if (ticketIdKey) {
          state.bossCrewLogExpanded[ticketIdKey] = els.bossCrewLogDetails.open;
        }
      });
    }

    els.refreshBtn.addEventListener("click", () => {
      void refreshDashboard();
    });

    document.addEventListener("keydown", handleGlobalKeydown);

    if (els.liveRefreshToggle) {
      els.liveRefreshToggle.addEventListener("click", () => {
        toggleLiveRefresh();
      });
    }

    if (els.refreshInterval) {
      els.refreshInterval.addEventListener("change", () => {
        setRefreshIntervalSeconds(els.refreshInterval.value);
      });
    }

    const onFilterChange = () => {
      state.filters.project = els.filterProject.value;
      state.filters.role = els.filterRole.value;
      state.filters.status = els.filterStatus.value;
      void refreshTelemetryOnly();
    };

    els.filterProject.addEventListener("change", onFilterChange);
    els.filterRole.addEventListener("change", onFilterChange);
    els.filterStatus.addEventListener("change", onFilterChange);

    els.filterResetBtn.addEventListener("click", () => {
      state.filters.project = "";
      state.filters.role = "";
      state.filters.status = "";
      state.overviewTelemetryExpanded = false;
      els.filterProject.value = "";
      els.filterRole.value = "";
      els.filterStatus.value = "";
      void refreshTelemetryOnly();
    });
  }

  setActiveTab(resolveInitialTabFromHash(), { updateHash: false });
  bindEvents();
  applyAutoRefreshSchedule();
  void refreshDashboard();
})();
