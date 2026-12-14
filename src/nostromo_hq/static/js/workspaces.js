  function renderWorkspaces(workspaces) {
    state.latestWorkspaces = workspaces;
    const statusInfo = collectorStatusMeta(workspaces.status);
    setBadge(els.workspacesStatusBadge, statusInfo.label, statusInfo.variant);
    els.workspacesSummary.textContent = `${workspaces.total_projects} projects · ${workspaces.dirty_projects} dirty`;
    if (els.archivedProjectsBtn && typeof workspaces.archived_count === "number") {
      els.archivedProjectsBtn.textContent = `Archived (${workspaces.archived_count})`;
    }
    if (typeof maybePrefetchDependenciesCount === "function") {
      maybePrefetchDependenciesCount();
    }
    setNotice(els.workspacesNotice, workspaces.error, workspaces.status === "unavailable");

    const swapChildren =
      typeof replaceNodeChildren === "function"
        ? replaceNodeChildren
        : (target, ...nodes) => {
          if (!target) return;
          if (typeof target.replaceChildren === "function") {
            target.replaceChildren(...nodes);
          } else {
            clearNode(target);
            for (const child of nodes) {
              if (child !== null && child !== undefined) target.appendChild(child);
            }
          }
        };

    if (!workspaces.projects || workspaces.projects.length === 0) {
      const empty = el("div", "empty-state");
      empty.appendChild(el("span", "badge badge-neutral", "Empty"));
      empty.appendChild(
        el("span", "empty-state-title", "No workspace project directories found.")
      );
      swapChildren(els.workspacesBody, empty);
      return;
    }

    const list = el("div", "workspace-list");
    for (let projectIndex = 0; projectIndex < workspaces.projects.length; projectIndex += 1) {
      const project = workspaces.projects[projectIndex];
      const projectKey = String(project.name || "");
      const rawDirtyCount = Number(project.dirty_files_count);
      const dirtyCount =
        Number.isFinite(rawDirtyCount) && rawDirtyCount > 0 ? Math.floor(rawDirtyCount) : 0;
      const isInteractiveDirty = Boolean(project.is_git_repo && project.dirty && dirtyCount > 0);
      if (!isInteractiveDirty && projectKey && state.workspaceDirtyExpanded[projectKey]) {
        delete state.workspaceDirtyExpanded[projectKey];
      }

      const card = el("article", "workspace-card is-interactive");
      card.setAttribute("role", "button");
      card.setAttribute("tabindex", "0");
      card.setAttribute("data-project", projectKey);
      card.setAttribute("aria-label", `Inspect ${projectKey} project overview`);
      card.addEventListener("click", () => {
        openProjectOverviewModal(projectKey, card);
      });
      card.addEventListener("keydown", (event) => {
        if (!event || event.target !== card) {
          return;
        }
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          openProjectOverviewModal(projectKey, card);
        }
      });

      const top = el("div", "workspace-top");
      const nameWrap = el("div", "workspace-name-wrap");
      nameWrap.appendChild(el("div", "workspace-name mono", project.name));
      const cue = el("span", "workspace-card-cue", "›");
      cue.setAttribute("aria-hidden", "true");
      nameWrap.appendChild(cue);
      top.appendChild(nameWrap);

      const badges = el("div", "workspace-badges");
      let dirtyPanel = null;
      if (project.is_git_repo) {
        const branchLabel = project.branch ? project.branch : "HEAD unborn";
        const branchBadge = el("span", "badge badge-info mono", branchLabel);
        if (project.branch) {
          setCustomTooltip(branchBadge, project.branch);
        }
        badges.appendChild(branchBadge);
        if (isInteractiveDirty) {
          const dirtyFiles = normalizeDirtyFiles(project);
          const panelId = `workspace-dirty-panel-${projectIndex}`;
          const isExpanded = Boolean(projectKey && state.workspaceDirtyExpanded[projectKey]);
          const dirtyBtn = el(
            "button",
            isExpanded
              ? "badge badge-warn dirty-pill-btn is-expanded"
              : "badge badge-warn dirty-pill-btn"
          );
          dirtyBtn.type = "button";
          dirtyBtn.setAttribute("aria-expanded", isExpanded ? "true" : "false");
          dirtyBtn.setAttribute("aria-controls", panelId);
          dirtyBtn.appendChild(el("span", "dirty-pill-label", `Dirty (${dirtyCount})`));
          const chevron = el("span", "dirty-pill-chevron", isExpanded ? "▾" : "▸");
          chevron.setAttribute("aria-hidden", "true");
          dirtyBtn.appendChild(chevron);
          setCustomTooltip(
            dirtyBtn,
            buildDirtyPillTooltip(dirtyCount, dirtyFiles, isExpanded),
            buildDirtyPillAriaLabel(dirtyCount, isExpanded)
          );
          dirtyPanel = buildWorkspaceDirtyPanel(
            panelId,
            dirtyCount,
            dirtyFiles,
            isExpanded,
            project.name
          );
          dirtyPanel.addEventListener("click", (event) => {
            if (event && typeof event.stopPropagation === "function") {
              event.stopPropagation();
            }
          });
          dirtyBtn.addEventListener("click", (event) => {
            if (event && typeof event.stopPropagation === "function") {
              event.stopPropagation();
            }
            const nextExpanded = dirtyBtn.getAttribute("aria-expanded") !== "true";
            if (projectKey) {
              if (nextExpanded) {
                state.workspaceDirtyExpanded[projectKey] = true;
              } else {
                delete state.workspaceDirtyExpanded[projectKey];
              }
            }
            dirtyBtn.setAttribute("aria-expanded", nextExpanded ? "true" : "false");
            dirtyBtn.classList.toggle("is-expanded", nextExpanded);
            chevron.textContent = nextExpanded ? "▾" : "▸";
            dirtyPanel.classList.toggle("hidden", !nextExpanded);
            hideDarkTooltip();
            setCustomTooltip(
              dirtyBtn,
              buildDirtyPillTooltip(dirtyCount, dirtyFiles, nextExpanded),
              buildDirtyPillAriaLabel(dirtyCount, nextExpanded)
            );
          });
          badges.appendChild(dirtyBtn);
        } else if (project.dirty) {
          badges.appendChild(el("span", "badge badge-warn", `Dirty (${dirtyCount})`));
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
        setCustomTooltip(subjectSpan, project.last_commit.subject);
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

      const ticketStatsRow = buildWorkspaceTicketStatsRow(projectKey, state.latestTickets);
      if (ticketStatsRow) {
        card.appendChild(ticketStatsRow);
      }

      if (typeof buildWorkspaceQualityRow === "function") {
        card.appendChild(buildWorkspaceQualityRow(projectKey, state.latestAuditLoops));
      }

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
        summary.addEventListener("click", (event) => {
          if (event && typeof event.stopPropagation === "function") {
            event.stopPropagation();
          }
        });
        summary.appendChild(el("span", "board-label", ".agent-board:"));
        summary.appendChild(el("span", "mono", summarizeBoardFiles(boardFiles)));
        details.appendChild(summary);
        const docsPanel = el("div", "board-files-list board-docs-panel");
        appendWorkspaceBoardChips(docsPanel, boardFiles, projectKey);
        details.appendChild(docsPanel);
        boardRow.appendChild(details);
      } else {
        boardRow.appendChild(el("span", "board-label", ".agent-board:"));
        if (boardFiles.length > 0) {
          const inlineDocs = el("div", "board-docs-inline");
          appendWorkspaceBoardChips(inlineDocs, boardFiles, projectKey);
          boardRow.appendChild(inlineDocs);
        } else {
          boardRow.appendChild(el("span", "panel-meta", "None"));
        }
      }
      const bottomRow = el("div", "workspace-bottom-row");
      bottomRow.appendChild(boardRow);

      const designStrip = el("div", "workspace-design-strip");
      const designChip = el("span", "ds-mode-chip");
      applyDesignModeChip(
        designChip,
        project.design_mode || "pragmatic",
        project.design_default_theme || "dark"
      );
      designStrip.appendChild(designChip);
      const studioBtn = el("button", "btn-ghost workspace-design-btn", "Design Studio");
      studioBtn.type = "button";
      studioBtn.setAttribute("data-ds-launch-project", projectKey);
      setCustomTooltip(
        studioBtn,
        `Configure design mode & BRAND.md for ${projectKey}`,
        `Open Design Studio for ${projectKey}`
      );
      studioBtn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") {
          event.stopPropagation();
        }
        openDesignStudioModal(projectKey, studioBtn);
      });
      designStrip.appendChild(studioBtn);
      bottomRow.appendChild(designStrip);
      card.appendChild(bottomRow);

      if (dirtyPanel) {
        card.appendChild(dirtyPanel);
      }

      list.appendChild(card);
    }

    swapChildren(els.workspacesBody, list);

    const uiDesignerPanel = document.getElementById("panel-tab-ui-designer");
    if (
      uiDesignerPanel &&
      typeof findDesignDirectChildByClass === "function" &&
      typeof syncUiDesignerStudioLauncher === "function"
    ) {
      const subviewBar = findDesignDirectChildByClass(uiDesignerPanel, "agent-subview-bar");
      if (subviewBar) {
        syncUiDesignerStudioLauncher(subviewBar);
      }
    }
  }

