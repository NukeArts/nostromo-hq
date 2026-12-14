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

