  function normalizeDirtyFiles(project) {
    if (!project || !Array.isArray(project.dirty_files)) {
      return [];
    }
    const entries = [];
    for (const entry of project.dirty_files) {
      if (!entry || typeof entry !== "object") {
        continue;
      }
      const rawPath =
        entry.path === null || entry.path === undefined ? "" : String(entry.path);
      if (!rawPath) {
        continue;
      }
      const rawStatus =
        entry.status === null || entry.status === undefined
          ? "?"
          : String(entry.status).trim() || "?";
      entries.push({ status: rawStatus, path: rawPath });
    }
    return entries;
  }

  function dirtyStatusToneClass(status) {
    const code = String(status || "").trim().toUpperCase();
    if (!code || code === "??") {
      return "is-untracked";
    }
    if (code.includes("R") || code.includes("C")) {
      return "is-renamed";
    }
    if (code.includes("M") || code.includes("U") || code.includes("T")) {
      return "is-modified";
    }
    if (code.includes("D")) {
      return "is-deleted";
    }
    if (code.includes("A")) {
      return "is-added";
    }
    return "is-untracked";
  }

  function buildDirtyPillTooltip(dirtyCount, dirtyFiles, isExpanded) {
    const lines = [];
    if (dirtyFiles.length > 0) {
      const preview = dirtyFiles.slice(0, TOOLTIP_MAX_DIRTY_FILES);
      for (const entry of preview) {
        lines.push(`${entry.status} ${entry.path}`);
      }
      const remaining = Math.max(0, dirtyCount - preview.length);
      if (remaining > 0) {
        lines.push(`… +${remaining} more`);
      }
    } else {
      lines.push(`Dirty files (${dirtyCount})`);
    }
    lines.push(isExpanded ? "Click to hide" : "Click to inspect");
    return lines.join("\n");
  }

  function buildDirtyPillAriaLabel(dirtyCount, isExpanded) {
    return `Dirty (${dirtyCount}) — ${isExpanded ? "hide" : "inspect"} dirty files`;
  }

  function renderUnifiedDiffLines(container, rawDiffText) {
    if (!container) return;
    if (typeof clearNode === "function") {
      clearNode(container);
    } else {
      container.textContent = "";
    }
    const text =
      typeof rawDiffText === "string" && rawDiffText.trim()
        ? rawDiffText
        : "Working tree is clean.";
    const lines = text.split(/\r?\n/);
    const frag =
      typeof document.createDocumentFragment === "function"
        ? document.createDocumentFragment()
        : container;
    for (const line of lines) {
      let tone = "is-ctx";
      if (
        line.startsWith("diff --git") ||
        line.startsWith("index ") ||
        line.startsWith("--- ") ||
        line.startsWith("+++ ") ||
        line.startsWith("new file mode") ||
        line.startsWith("deleted file mode") ||
        line.startsWith("rename ") ||
        line.startsWith("Binary files ")
      ) {
        tone = "is-meta";
      } else if (line.startsWith("@@")) {
        tone = "is-hunk";
      } else if (line.startsWith("+")) {
        tone = "is-add";
      } else if (line.startsWith("-")) {
        tone = "is-del";
      }
      const lineEl = el("span", `workspace-dirty-diff-line ${tone}`, line || " ");
      frag.appendChild(lineEl);
    }
    if (frag !== container) {
      container.appendChild(frag);
    }
  }

  function buildWorkspaceDirtyPanel(
    panelId,
    dirtyCount,
    dirtyFiles,
    isExpanded,
    projectName = ""
  ) {
    const panel = el(
      "div",
      isExpanded ? "workspace-dirty-panel" : "workspace-dirty-panel hidden"
    );
    panel.id = panelId;
    panel.setAttribute("role", "region");
    panel.setAttribute("aria-label", `Dirty files (${dirtyCount})`);

    const headerEl = el("div", "workspace-dirty-header", `Dirty files (${dirtyCount})`);
    const safeProject = typeof projectName === "string" ? projectName.trim() : "";

    let statusNoteEl = null;
    let diffPreviewEl = null;

    if (safeProject) {
      const topRow = el("div", "workspace-dirty-top-row");
      topRow.appendChild(headerEl);

      const actions = el("div", "workspace-dirty-actions");
      statusNoteEl = el("div", "workspace-dirty-action-note hidden");
      diffPreviewEl = el("pre", "workspace-dirty-diff mono hidden");

      const showNote = (text, isError = false) => {
        if (!statusNoteEl) return;
        statusNoteEl.textContent = text;
        statusNoteEl.classList.toggle("hidden", !text);
        statusNoteEl.classList.toggle("is-error", Boolean(isError));
      };

      const diffBtn = el("button", "btn-ghost workspace-dirty-action-btn", "Diff");
      diffBtn.type = "button";
      diffBtn.setAttribute("data-tooltip", "Preview git diff for these dirty files");
      diffBtn.addEventListener("click", async (event) => {
        if (event && typeof event.stopPropagation === "function") event.stopPropagation();
        if (!diffPreviewEl) return;
        if (!diffPreviewEl.classList.contains("hidden")) {
          diffPreviewEl.classList.add("hidden");
          diffBtn.classList.remove("is-active");
          return;
        }
        diffBtn.disabled = true;
        showNote("Loading diff…");
        try {
          const resp = await fetch(
            `/api/projects/${encodeURIComponent(safeProject)}/git/diff`,
            { headers: { Accept: "application/json" }, cache: "no-store" }
          );
          const payload = await resp.json().catch(() => ({}));
          if (!resp.ok) {
            throw new Error(payload.detail || `Failed to load diff (HTTP ${resp.status})`);
          }
          renderUnifiedDiffLines(
            diffPreviewEl,
            payload.diff_text || "Working tree is clean."
          );
          diffPreviewEl.classList.remove("hidden");
          diffBtn.classList.add("is-active");
          showNote("");
        } catch (err) {
          showNote(err && err.message ? err.message : "Could not load diff.", true);
        } finally {
          diffBtn.disabled = false;
        }
      });

      const stashBtn = el("button", "btn-secondary workspace-dirty-action-btn", "Stash");
      stashBtn.type = "button";
      stashBtn.setAttribute(
        "data-tooltip",
        "Safely stash dirty changes (reversible via git stash pop) so repo becomes clean"
      );

      const discardBtn = el(
        "button",
        "btn-ghost workspace-dirty-action-btn is-danger",
        "Discard"
      );
      discardBtn.type = "button";
      discardBtn.setAttribute(
        "data-tooltip",
        "Discard uncommitted edits & untracked files (asks confirmation)"
      );

      const confirmWrap = el("span", "workspace-dirty-confirm hidden");
      const confirmDiscardBtn = el(
        "button",
        "btn-secondary workspace-dirty-action-btn is-danger",
        "Confirm Discard"
      );
      confirmDiscardBtn.type = "button";
      const cancelDiscardBtn = el("button", "btn-ghost workspace-dirty-action-btn", "Cancel");
      cancelDiscardBtn.type = "button";
      confirmWrap.appendChild(confirmDiscardBtn);
      confirmWrap.appendChild(cancelDiscardBtn);

      const runGitAction = async (actionName) => {
        stashBtn.disabled = true;
        discardBtn.disabled = true;
        confirmDiscardBtn.disabled = true;
        showNote(actionName === "stash" ? "Stashing changes…" : "Discarding changes…");
        try {
          const resp = await fetch(
            `/api/projects/${encodeURIComponent(safeProject)}/git/${actionName}`,
            { method: "POST", headers: { Accept: "application/json" } }
          );
          const payload = await resp.json().catch(() => ({}));
          if (!resp.ok) {
            throw new Error(payload.detail || `Git ${actionName} failed (HTTP ${resp.status})`);
          }
          if (state && state.expandedDirtyProjects) {
            state.expandedDirtyProjects.delete(safeProject);
          }
          showNote(payload.message || `Repo cleaned via ${actionName}.`);
          if (typeof refreshDashboard === "function") {
            void refreshDashboard();
          }
        } catch (err) {
          showNote(err && err.message ? err.message : `Git ${actionName} failed.`, true);
        } finally {
          stashBtn.disabled = false;
          discardBtn.disabled = false;
          confirmDiscardBtn.disabled = false;
          confirmWrap.classList.add("hidden");
          discardBtn.classList.remove("hidden");
        }
      };

      stashBtn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") event.stopPropagation();
        void runGitAction("stash");
      });
      discardBtn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") event.stopPropagation();
        discardBtn.classList.add("hidden");
        confirmWrap.classList.remove("hidden");
      });
      cancelDiscardBtn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") event.stopPropagation();
        confirmWrap.classList.add("hidden");
        discardBtn.classList.remove("hidden");
      });
      confirmDiscardBtn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") event.stopPropagation();
        void runGitAction("discard");
      });

      actions.appendChild(diffBtn);
      actions.appendChild(stashBtn);
      actions.appendChild(discardBtn);
      actions.appendChild(confirmWrap);
      topRow.appendChild(actions);
      panel.appendChild(topRow);
      panel.appendChild(statusNoteEl);
    } else {
      panel.appendChild(headerEl);
    }

    if (dirtyFiles.length === 0) {
      panel.appendChild(
        el("div", "workspace-dirty-empty", "File-level details unavailable.")
      );
      if (diffPreviewEl) panel.appendChild(diffPreviewEl);
      return panel;
    }

    const visibleEntries = dirtyFiles.slice(0, UI_MAX_DIRTY_FILES);
    const ul = el("ul", "workspace-dirty-list");
    for (const entry of visibleEntries) {
      const li = el("li", "workspace-dirty-item");
      const statusEl = el(
        "span",
        `workspace-dirty-status ${dirtyStatusToneClass(entry.status)}`,
        entry.status
      );
      const pathEl = el("span", "workspace-dirty-path", entry.path);
      li.appendChild(statusEl);
      li.appendChild(pathEl);
      ul.appendChild(li);
    }
    panel.appendChild(ul);

    const remaining = Math.max(0, dirtyCount - visibleEntries.length);
    if (remaining > 0) {
      panel.appendChild(el("div", "workspace-dirty-more", `… +${remaining} more`));
    }
    if (diffPreviewEl) {
      panel.appendChild(diffPreviewEl);
    }

    return panel;
  }

  const WORKSPACE_BOARD_DOC_ORDER = [
    "SPEC.md",
    "DESIGN.md",
    "DEV_HANDOFF.md",
    "QA_REPORT.md",
    "UI_GRADE.md",
  ];

  function isWorkspaceScreenshotPath(rawPath) {
    const lower = String(rawPath || "").trim().toLowerCase();
    return (
      lower.startsWith("screenshots/") ||
      lower.endsWith(".png") ||
      lower.endsWith(".jpg") ||
      lower.endsWith(".jpeg") ||
      lower.endsWith(".webp")
    );
  }

  function isWorkspaceDotfilePath(rawPath) {
    const normalized = String(rawPath || "").trim();
    if (!normalized) {
      return true;
    }
    return normalized.split("/").some((segment) => segment.startsWith("."));
  }

  function classifyWorkspaceBoardFiles(files) {
    const foundDocs = new Set();
    let screenshotsCount = 0;
    const list = Array.isArray(files) ? files : [];
    for (const rawFile of list) {
      const text = String(rawFile || "").trim();
      if (!text) {
        continue;
      }
      if (isWorkspaceDotfilePath(text)) {
        continue;
      }
      if (isWorkspaceScreenshotPath(text)) {
        screenshotsCount += 1;
        continue;
      }
      const target = resolveBoardArtifactTarget(text);
      if (target && target.filename) {
        foundDocs.add(target.filename);
      }
    }
    const docs = WORKSPACE_BOARD_DOC_ORDER.filter((doc) => foundDocs.has(doc));
    return { docs, screenshotsCount };
  }

  function appendWorkspaceBoardChips(container, boardFiles, projectName) {
    const { docs, screenshotsCount } = classifyWorkspaceBoardFiles(boardFiles);
    if (docs.length === 0 && screenshotsCount === 0) {
      container.appendChild(el("span", "panel-meta", "None"));
      return;
    }
    for (const docName of docs) {
      const chip = createArtifactJumpToken(docName, { project: projectName });
      chip.classList.add("board-doc-chip");
      container.appendChild(chip);
    }
    if (screenshotsCount > 0) {
      container.appendChild(
        el(
          "span",
          "board-screenshots-count mono",
          `${screenshotsCount} screenshot${screenshotsCount === 1 ? "" : "s"}`
        )
      );
    }
  }

  function computeProjectTicketCounts(projectName, ticketsPayload) {
    if (
      !projectName ||
      !ticketsPayload ||
      ticketsPayload.status === "unavailable" ||
      !Array.isArray(ticketsPayload.tickets)
    ) {
      return null;
    }
    let open = 0;
    let inProgress = 0;
    let inReview = 0;
    let blocked = 0;
    let done = 0;
    let total = 0;
    for (const ticket of ticketsPayload.tickets) {
      if (!ticket || ticket.project !== projectName) {
        continue;
      }
      total += 1;
      if (ticket.status === "open") {
        open += 1;
      } else if (ticket.status === "in_progress") {
        inProgress += 1;
      } else if (ticket.status === "in_review") {
        inReview += 1;
      } else if (ticket.status === "blocked") {
        blocked += 1;
      } else if (ticket.status === "done") {
        done += 1;
      }
    }
    return {
      open,
      in_progress: inProgress,
      in_review: inReview,
      active: inProgress + inReview,
      blocked,
      done,
      total,
    };
  }

  function buildWorkspaceTicketStatsRow(projectKey, ticketsPayload) {
    const counts = computeProjectTicketCounts(projectKey, ticketsPayload);
    if (!counts) {
      return null;
    }
    const row = el("div", "workspace-ticket-stats mono");

    const openBtn = el(
      "button",
      "workspace-ticket-link workspace-ticket-open",
      `${counts.open} open`
    );
    openBtn.type = "button";
    openBtn.setAttribute("data-project", projectKey);
    openBtn.setAttribute("data-status", "open");
    const openTip = `View open tickets for ${projectKey} in Boss`;
    setCustomTooltip(openBtn, openTip, openTip);
    openBtn.addEventListener("click", (event) => {
      if (event && typeof event.stopPropagation === "function") {
        event.stopPropagation();
      }
      hideDarkTooltip();
      navigateToBossProjectFilter(projectKey, "open");
    });
    row.appendChild(openBtn);

    if (counts.active > 0) {
      row.appendChild(el("span", "workspace-ticket-sep", "·"));
      const activeStatus =
        counts.in_progress > 0 && counts.in_review === 0
          ? "in_progress"
          : counts.in_review > 0 && counts.in_progress === 0
            ? "in_review"
            : "";
      const activeBtn = el(
        "button",
        "workspace-ticket-link workspace-ticket-active",
        `${counts.active} active`
      );
      activeBtn.type = "button";
      activeBtn.setAttribute("data-project", projectKey);
      activeBtn.setAttribute("data-status", activeStatus);
      const activeTip = `View active tickets for ${projectKey} in Boss`;
      setCustomTooltip(activeBtn, activeTip, activeTip);
      activeBtn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") {
          event.stopPropagation();
        }
        hideDarkTooltip();
        navigateToBossProjectFilter(projectKey, activeStatus);
      });
      row.appendChild(activeBtn);
    }

    if (counts.blocked > 0) {
      row.appendChild(el("span", "workspace-ticket-sep", "·"));
      const blockedBtn = el(
        "button",
        "workspace-ticket-link workspace-ticket-blocked",
        `${counts.blocked} blocked`
      );
      blockedBtn.type = "button";
      blockedBtn.setAttribute("data-project", projectKey);
      blockedBtn.setAttribute("data-status", "blocked");
      const blockedTip = `View blocked tickets for ${projectKey} in Boss`;
      setCustomTooltip(blockedBtn, blockedTip, blockedTip);
      blockedBtn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") {
          event.stopPropagation();
        }
        hideDarkTooltip();
        navigateToBossProjectFilter(projectKey, "blocked");
      });
      row.appendChild(blockedBtn);
    }

    return row;
  }

  function isSafeHttpUrl(rawUrl) {
    if (typeof rawUrl !== "string") {
      return false;
    }
    const trimmed = rawUrl.trim();
    return /^https?:\/\//i.test(trimmed);
  }

  function isSafeProjectDownloadUrl(rawUrl) {
    return typeof rawUrl === "string" && rawUrl.startsWith("/api/projects/");
  }

  function formatProjectCrewStage(rawStage) {
    const cleaned = String(rawStage || "").trim();
    if (!cleaned) {
      return "Running";
    }
    const compact = formatCrewCompactStageLabel({
      status: "running",
      current_stage: cleaned,
    });
    if (compact && compact !== "Starting…") {
      return compact;
    }
    return cleaned
      .replace(/[_-]+/g, " ")
      .replace(/\b\w/g, (ch) => ch.toUpperCase());
  }

  function renderProjectModalLoading(projectName) {
    if (els.projectModalTitle) {
      els.projectModalTitle.textContent = projectName;
    }
    if (els.projectModalServiceBadge) {
      setBadge(els.projectModalServiceBadge, "Checking…", "neutral");
    }
    if (els.projectModalOpenApp) {
      els.projectModalOpenApp.classList.add("hidden");
      els.projectModalOpenApp.removeAttribute("href");
    }
    if (els.projectModalError) {
      clearNode(els.projectModalError);
      els.projectModalError.classList.add("hidden");
    }
    if (els.projectModalBody) {
      els.projectModalBody.classList.remove("hidden");
    }
    if (els.projectModalDescription) {
      els.projectModalDescription.textContent = "Loading project details…";
      els.projectModalDescription.classList.add("is-muted");
    }
    if (els.projectModalGitBody) {
      clearNode(els.projectModalGitBody);
      els.projectModalGitBody.appendChild(
        el("span", "project-modal-placeholder mono", "Checking repository…")
      );
    }
    if (els.projectModalTicketsBody) {
      clearNode(els.projectModalTicketsBody);
      els.projectModalTicketsBody.appendChild(
        el("span", "project-modal-placeholder mono", "Checking tickets…")
      );
    }
    if (els.projectModalCrewStrip) {
      clearNode(els.projectModalCrewStrip);
      els.projectModalCrewStrip.classList.add("hidden");
    }
    if (els.projectModalDesignChip) {
      const knownProject = findWorkspaceProjectRecord(projectName);
      applyDesignModeChip(
        els.projectModalDesignChip,
        (knownProject && knownProject.design_mode) || "pragmatic",
        (knownProject && knownProject.design_default_theme) || "dark"
      );
    }

    if (els.projectModalDownloadsBody) {
      clearNode(els.projectModalDownloadsBody);
      els.projectModalDownloadsBody.appendChild(
        el("p", "project-modal-downloads-empty", "Checking downloadable packages…")
      );
    }
  }

  function renderProjectModalError(projectName, message) {
    if (els.projectModalServiceBadge) {
      setBadge(els.projectModalServiceBadge, "Unavailable", "danger");
    }
    if (els.projectModalOpenApp) {
      els.projectModalOpenApp.classList.add("hidden");
      els.projectModalOpenApp.removeAttribute("href");
    }
    if (els.projectModalError) {
      clearNode(els.projectModalError);
      els.projectModalError.classList.remove("hidden");
      const textSpan = el(
        "span",
        "project-modal-error-text",
        message || "Failed to load project overview."
      );
      const retryBtn = el("button", "btn-secondary project-modal-retry-btn", "Retry");
      retryBtn.type = "button";
      retryBtn.addEventListener("click", () => {
        void fetchProjectOverview(projectName);
      });
      els.projectModalError.appendChild(textSpan);
      els.projectModalError.appendChild(retryBtn);
    }
    if (els.projectModalBody) {
      els.projectModalBody.classList.add("hidden");
    }
    if (els.projectModalDescription) {
      els.projectModalDescription.textContent = "Project details could not be loaded.";
      els.projectModalDescription.classList.add("is-muted");
    }
    if (els.projectModalGitBody) {
      clearNode(els.projectModalGitBody);
    }
    if (els.projectModalTicketsBody) {
      clearNode(els.projectModalTicketsBody);
    }
    if (els.projectModalCrewStrip) {
      clearNode(els.projectModalCrewStrip);
      els.projectModalCrewStrip.classList.add("hidden");
    }
    if (els.projectModalDesignChip) {
      const knownProject = findWorkspaceProjectRecord(projectName);
      applyDesignModeChip(
        els.projectModalDesignChip,
        (knownProject && knownProject.design_mode) || "pragmatic",
        (knownProject && knownProject.design_default_theme) || "dark"
      );
    }

    if (els.projectModalDownloadsBody) {
      clearNode(els.projectModalDownloadsBody);
    }
  }

