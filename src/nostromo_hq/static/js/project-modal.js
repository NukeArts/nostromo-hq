  function renderProjectModalData(overview) {
    if (!overview) {
      return;
    }
    if (els.projectModalError) {
      clearNode(els.projectModalError);
      els.projectModalError.classList.add("hidden");
    }
    if (els.projectModalBody) {
      els.projectModalBody.classList.remove("hidden");
    }
    if (els.projectModalTitle) {
      els.projectModalTitle.textContent = overview.name || "—";
    }
    if (els.projectModalVersionBadge) {
      const ver = typeof overview.version === "string" ? overview.version.trim() : "";
      if (ver) {
        els.projectModalVersionBadge.textContent = ver;
        els.projectModalVersionBadge.classList.remove("hidden");
      } else {
        els.projectModalVersionBadge.textContent = "";
        els.projectModalVersionBadge.classList.add("hidden");
      }
    }

    renderProjectModalDocs(overview, "readme");

    const svc = overview.service || null;
    if (els.projectModalServiceBadge) {
      if (!svc) {
        setBadge(els.projectModalServiceBadge, "CLI", "neutral");
      } else if (svc.active) {
        const label = svc.port ? `Running :${svc.port}` : "Running";
        setBadge(els.projectModalServiceBadge, label, "ok");
      } else {
        setBadge(els.projectModalServiceBadge, "Stopped", "warn");
      }
    }

    if (els.projectModalOpenApp) {
      const liveUrl = svc && svc.active ? svc.lan_url || svc.local_url : null;
      if (liveUrl && isSafeHttpUrl(liveUrl)) {
        els.projectModalOpenApp.href = liveUrl;
        els.projectModalOpenApp.rel = "noopener noreferrer";
        els.projectModalOpenApp.target = "_blank";
        els.projectModalOpenApp.classList.remove("hidden");
        setCustomTooltip(
          els.projectModalOpenApp,
          `Open ${liveUrl} in new tab`,
          `Open ${overview.name} app at ${liveUrl}`
        );
      } else {
        els.projectModalOpenApp.classList.add("hidden");
        els.projectModalOpenApp.removeAttribute("href");
      }
    }

    if (els.projectModalDescription) {
      const desc = typeof overview.description === "string" ? overview.description.trim() : "";
      if (desc) {
        els.projectModalDescription.textContent = desc;
        els.projectModalDescription.classList.remove("is-muted");
      } else {
        els.projectModalDescription.textContent = "No project description found.";
        els.projectModalDescription.classList.add("is-muted");
      }
    }

    if (els.projectModalGitBody) {
      clearNode(els.projectModalGitBody);
      const git = overview.git || {};
      if (!git.is_git_repo) {
        els.projectModalGitBody.appendChild(
          el("div", "project-modal-meta-muted", "Not a Git repository")
        );
      } else {
        const topLine = el("div", "project-modal-git-line mono");
        const branchText = git.branch || "HEAD unborn";
        const branchEl = el("span", "project-modal-git-branch", branchText);
        setCustomTooltip(branchEl, branchText);
        topLine.appendChild(branchEl);
        topLine.appendChild(el("span", "project-modal-meta-sep", "·"));
        if (git.dirty) {
          const dirtyCount = Number(git.dirty_files_count) || 0;
          topLine.appendChild(
            el("span", "project-modal-git-status is-dirty", `Dirty (${dirtyCount})`)
          );
        } else {
          topLine.appendChild(el("span", "project-modal-git-status is-clean", "Clean"));
        }
        els.projectModalGitBody.appendChild(topLine);

        if (git.last_commit) {
          const commitLine = el("div", "project-modal-commit-line");
          commitLine.appendChild(
            el("span", "commit-sha mono", git.last_commit.short_sha || "")
          );
          const subj = el("span", "project-modal-commit-subject", git.last_commit.subject || "");
          if (git.last_commit.subject) {
            setCustomTooltip(subj, git.last_commit.subject);
          }
          commitLine.appendChild(subj);
          els.projectModalGitBody.appendChild(commitLine);
          if (git.last_commit.committed_at) {
            els.projectModalGitBody.appendChild(
              el(
                "div",
                "project-modal-meta-sub mono",
                formatTimestamp(git.last_commit.committed_at)
              )
            );
          }
        } else {
          els.projectModalGitBody.appendChild(
            el("div", "project-modal-meta-muted", "No commits yet")
          );
        }
      }
    }

    const tickets = overview.tickets || {};
    if (els.projectModalTicketsBody) {
      clearNode(els.projectModalTicketsBody);
      const done = Number(tickets.done) || 0;
      const open = Number(tickets.open) || 0;
      const inProgress = Number(tickets.in_progress) || 0;
      const inReview = Number(tickets.in_review) || 0;
      const blocked = Number(tickets.blocked) || 0;
      const active = inProgress + inReview;
      const total = Number(tickets.total) || done + open + active + blocked;

      const summaryParts = [`${done} Done`, `${open} Open`, `${active} Active`];
      if (blocked > 0) {
        summaryParts.push(`${blocked} Blocked`);
      }
      els.projectModalTicketsBody.appendChild(
        el("div", "project-modal-tickets-summary mono", summaryParts.join(" · "))
      );
      els.projectModalTicketsBody.appendChild(
        el(
          "div",
          "project-modal-meta-sub mono",
          total > 0 ? `${total} total ticket${total === 1 ? "" : "s"}` : "No tickets tracked yet"
        )
      );
    }

    if (els.projectModalCrewStrip) {
      clearNode(els.projectModalCrewStrip);
      const activeCrew = tickets.active_crew || null;
      if (activeCrew && activeCrew.ticket_key) {
        els.projectModalCrewStrip.classList.remove("hidden");
        const crewBtn = el("button", "project-modal-crew-btn");
        crewBtn.type = "button";
        crewBtn.setAttribute("data-ticket-key", activeCrew.ticket_key);
        const crewLeft = el("span", "project-modal-crew-left");
        const liveDot = el("span", "live-dot", "");
        liveDot.setAttribute("aria-hidden", "true");
        crewLeft.appendChild(liveDot);
        const actorLabel = activeCrew.crew_id ? `${activeCrew.crew_id} · ` : "Active Crew · ";
        crewLeft.appendChild(
          el("span", "project-modal-crew-ident mono", `${actorLabel}${activeCrew.ticket_key}`)
        );
        crewLeft.appendChild(
          el("span", "project-modal-crew-stage", formatProjectCrewStage(activeCrew.stage))
        );
        crewBtn.appendChild(crewLeft);
        crewBtn.appendChild(el("span", "project-modal-crew-cta", "Open in Boss →"));
        const crewTip = `Jump to ${activeCrew.ticket_key} in Boss tab`;
        setCustomTooltip(crewBtn, crewTip, crewTip);
        crewBtn.addEventListener("click", () => {
          closeProjectOverviewModal({ restoreFocus: false });
          void navigateToTicketKey(activeCrew.ticket_key);
        });
        els.projectModalCrewStrip.appendChild(crewBtn);
      } else {
        els.projectModalCrewStrip.classList.add("hidden");
      }
    }

    if (els.projectModalDesignChip) {
      applyDesignModeChip(
        els.projectModalDesignChip,
        overview.design_mode || "pragmatic",
        overview.design_default_theme || "dark"
      );
    }

    if (els.projectModalDownloadsBody) {
      clearNode(els.projectModalDownloadsBody);
      const downloads = Array.isArray(overview.downloads) ? overview.downloads : [];
      if (downloads.length === 0) {
        els.projectModalDownloadsBody.appendChild(
          el("p", "project-modal-downloads-empty", "No downloadable packages")
        );
      } else {
        const ul = el("ul", "project-downloads-list");
        for (const item of downloads) {
          if (!item || !isSafeProjectDownloadUrl(item.download_url)) {
            continue;
          }
          const li = el("li", "project-download-row");
          const info = el("div", "project-download-info");
          info.appendChild(el("span", "project-download-name mono", item.filename || item.id));
          info.appendChild(
            el(
              "span",
              "project-download-meta mono",
              `${item.label || "Package"} · ${formatBytes(item.size_bytes)}`
            )
          );
          li.appendChild(info);

          const link = el("a", "btn-secondary project-download-link", "Download");
          link.href = item.download_url;
          if (item.filename) {
            link.setAttribute("download", item.filename);
          }
          setCustomTooltip(
            link,
            `Download ${item.filename || "package"}`,
            `Download ${item.filename || "package"}`
          );
          li.appendChild(link);
          ul.appendChild(li);
        }
        if (ul.childNodes.length === 0) {
          els.projectModalDownloadsBody.appendChild(
            el("p", "project-modal-downloads-empty", "No downloadable packages")
          );
        } else {
          els.projectModalDownloadsBody.appendChild(ul);
        }
      }
    }

    if (els.projectModalArchiveSection && els.projectModalArchiveActions) {
      clearNode(els.projectModalArchiveActions);
      els.projectModalArchiveSection.classList.remove("hidden");
      const isProtected = Boolean(overview.protected);
      const hasActiveCrew = Boolean(tickets.active_crew && tickets.active_crew.ticket_key);
      if (isProtected) {
        const badge = el("span", "badge badge-neutral", "Protected");
        setCustomTooltip(badge, "Core Nostromo infrastructure cannot be archived");
        els.projectModalArchiveActions.appendChild(badge);
      } else {
        const renderArchiveIdle = () => {
          clearNode(els.projectModalArchiveActions);
          const archBtn = el("button", "btn-secondary", "Archive Project");
          archBtn.type = "button";
          archBtn.disabled = hasActiveCrew;
          if (hasActiveCrew) {
            setCustomTooltip(archBtn, "Cannot archive while an active crew is running on this project");
          }
          archBtn.addEventListener("click", () => {
            clearNode(els.projectModalArchiveActions);
            const confirmBtn = el("button", "btn-danger-outline", "Confirm Archive");
            confirmBtn.type = "button";
            const cancelBtn = el("button", "btn-ghost", "Cancel");
            cancelBtn.type = "button";
            cancelBtn.addEventListener("click", renderArchiveIdle);
            confirmBtn.addEventListener("click", async () => {
              confirmBtn.disabled = true;
              confirmBtn.textContent = "Archiving…";
              try {
                const resp = await fetch(
                  `/api/projects/${encodeURIComponent(overview.name)}/archive`,
                  { method: "POST", headers: { Accept: "application/json" } }
                );
                if (!resp.ok) {
                  const err = await resp.json().catch(() => null);
                  throw new Error((err && err.detail) || `Archive failed (HTTP ${resp.status})`);
                }
                closeProjectOverviewModal({ restoreFocus: false });
                void fetchArchivedProjectsCount();
                if (typeof refreshAll === "function") {
                  void refreshAll({ quiet: true });
                }
              } catch (err) {
                setNotice(
                  els.projectModalError,
                  err && err.message ? err.message : "Failed to archive project.",
                  true
                );
                renderArchiveIdle();
              }
            });
            els.projectModalArchiveActions.appendChild(confirmBtn);
            els.projectModalArchiveActions.appendChild(cancelBtn);
          });
          els.projectModalArchiveActions.appendChild(archBtn);
        };
        renderArchiveIdle();
      }
    }
  }

  async function fetchArchivedProjectsCount() {
    if (!els.archivedProjectsBtn) return [];
    try {
      const resp = await fetch("/api/projects/archived", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!resp.ok) return [];
      const data = await resp.json();
      const items = Array.isArray(data && data.projects) ? data.projects : [];
      els.archivedProjectsBtn.textContent = `Archived (${items.length})`;
      if (els.archivedProjectsCountBadge) {
        els.archivedProjectsCountBadge.textContent = String(items.length);
      }
      return items;
    } catch {
      return [];
    }
  }

  function renderArchivedProjectsList(items) {
    if (!els.archivedProjectsList) return;
    clearNode(els.archivedProjectsList);
    if (!Array.isArray(items) || items.length === 0) {
      els.archivedProjectsList.appendChild(
        el("div", "empty-state", "No archived workspace projects.")
      );
      return;
    }
    for (const item of items) {
      const card = el("div", "archived-project-card");
      const top = el("div", "archived-project-top");
      const ident = el("div", "archived-project-ident");
      ident.appendChild(el("span", "archived-project-name mono", item.name));
      if (item.had_service) {
        ident.appendChild(el("span", "badge badge-info", "Service"));
      }
      if (item.had_data_dir) {
        ident.appendChild(el("span", "badge badge-neutral", "Data"));
      }
      top.appendChild(ident);

      const actions = el("div", "archived-project-actions");
      const restoreBtn = el("button", "btn-secondary", "Restore");
      restoreBtn.type = "button";
      restoreBtn.addEventListener("click", async () => {
        restoreBtn.disabled = true;
        restoreBtn.textContent = "Restoring…";
        setNotice(els.archivedProjectsError, null);
        try {
          const resp = await fetch(`/api/projects/${encodeURIComponent(item.name)}/restore`, {
            method: "POST",
            headers: { "Content-Type": "application/json", Accept: "application/json" },
            body: JSON.stringify({ restart_service: true }),
          });
          if (!resp.ok) {
            const err = await resp.json().catch(() => null);
            throw new Error((err && err.detail) || `Restore failed (HTTP ${resp.status})`);
          }
          const updated = await fetchArchivedProjectsCount();
          renderArchivedProjectsList(updated);
          if (typeof refreshAll === "function") {
            void refreshAll({ quiet: true });
          }
        } catch (err) {
          setNotice(
            els.archivedProjectsError,
            err && err.message ? err.message : "Failed to restore project.",
            true
          );
          restoreBtn.disabled = false;
          restoreBtn.textContent = "Restore";
        }
      });

      const delBtn = el("button", "btn-danger-outline", "Delete Permanently");
      delBtn.type = "button";
      actions.appendChild(restoreBtn);
      actions.appendChild(delBtn);
      top.appendChild(actions);
      card.appendChild(top);

      const metaParts = [
        `Archived ${formatTimestamp(item.archived_at)}`,
        formatBytes(item.size_bytes || 0),
      ];
      if (item.last_commit_sha) {
        metaParts.push(`${item.last_commit_sha}${item.last_commit_subject ? ` ${item.last_commit_subject}` : ""}`);
      }
      card.appendChild(el("div", "archived-project-meta mono", metaParts.join(" · ")));

      const confirmWrap = el("div", "archive-delete-confirm-box hidden");
      const input = el("textarea", "archive-delete-input");
      input.rows = 1;
      input.placeholder = `Type "${item.name}" to confirm`;
      input.setAttribute("aria-label", `Type ${item.name} to confirm permanent delete`);
      const confirmDelBtn = el("button", "btn-danger-outline", "Confirm Permanent Delete");
      confirmDelBtn.type = "button";
      confirmDelBtn.disabled = true;
      const cancelDelBtn = el("button", "btn-ghost", "Cancel");
      cancelDelBtn.type = "button";

      input.addEventListener("input", () => {
        confirmDelBtn.disabled = input.value.trim() !== item.name;
      });
      cancelDelBtn.addEventListener("click", () => {
        input.value = "";
        confirmDelBtn.disabled = true;
        confirmWrap.classList.add("hidden");
      });
      delBtn.addEventListener("click", () => {
        confirmWrap.classList.toggle("hidden");
        if (!confirmWrap.classList.contains("hidden") && typeof input.focus === "function") {
          input.focus();
        }
      });
      confirmDelBtn.addEventListener("click", async () => {
        confirmDelBtn.disabled = true;
        confirmDelBtn.textContent = "Deleting…";
        setNotice(els.archivedProjectsError, null);
        try {
          const resp = await fetch(`/api/projects/${encodeURIComponent(item.name)}/archive`, {
            method: "DELETE",
            headers: { "Content-Type": "application/json", Accept: "application/json" },
            body: JSON.stringify({ confirm_name: input.value.trim() }),
          });
          if (!resp.ok) {
            const err = await resp.json().catch(() => null);
            throw new Error((err && err.detail) || `Delete failed (HTTP ${resp.status})`);
          }
          const updated = await fetchArchivedProjectsCount();
          renderArchivedProjectsList(updated);
        } catch (err) {
          setNotice(
            els.archivedProjectsError,
            err && err.message ? err.message : "Failed to permanently delete project.",
            true
          );
          confirmDelBtn.disabled = false;
          confirmDelBtn.textContent = "Confirm Permanent Delete";
        }
      });

      confirmWrap.appendChild(input);
      confirmWrap.appendChild(confirmDelBtn);
      confirmWrap.appendChild(cancelDelBtn);
      card.appendChild(confirmWrap);
      els.archivedProjectsList.appendChild(card);
    }
  }

  function closeArchivedProjectsModal({ restoreFocus = true, fromPopstate = false } = {}) {
    if (!els.archivedProjectsBackdrop) return;
    const prevTrigger = state.archivedProjectsTriggerEl;
    state.archivedProjectsModalOpen = false;
    state.archivedProjectsTriggerEl = null;
    els.archivedProjectsBackdrop.classList.add("hidden");
    els.archivedProjectsBackdrop.setAttribute("aria-hidden", "true");
    setNotice(els.archivedProjectsError, null);
    if (state.archivedProjectsHistoryPushed) {
      state.archivedProjectsHistoryPushed = false;
      if (
        !fromPopstate &&
        typeof window !== "undefined" &&
        window.history &&
        window.history.state &&
        typeof window.history.state === "object" &&
        window.history.state.__hqArchivedProjectsModal &&
        typeof window.history.back === "function"
      ) {
        state.ignoringOverlayPopstate = true;
        try {
          window.history.back();
        } catch (_backErr) {
          state.ignoringOverlayPopstate = false;
        }
      }
    }
    if (
      restoreFocus &&
      prevTrigger &&
      prevTrigger.isConnected !== false &&
      typeof prevTrigger.focus === "function"
    ) {
      prevTrigger.focus();
    }
  }

  async function openArchivedProjectsModal(triggerEl = null) {
    if (!els.archivedProjectsBackdrop) return;
    hideDarkTooltip();
    state.archivedProjectsModalOpen = true;
    state.archivedProjectsTriggerEl =
      triggerEl || document.activeElement || els.archivedProjectsBtn || null;
    if (
      !state.archivedProjectsHistoryPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.pushState === "function"
    ) {
      try {
        const prevState =
          window.history.state && typeof window.history.state === "object"
            ? window.history.state
            : {};
        window.history.pushState({ ...prevState, __hqArchivedProjectsModal: true }, "");
        state.archivedProjectsHistoryPushed = true;
      } catch (_histErr) {
        state.archivedProjectsHistoryPushed = false;
      }
    }
    setNotice(els.archivedProjectsError, null);
    els.archivedProjectsBackdrop.classList.remove("hidden");
    els.archivedProjectsBackdrop.setAttribute("aria-hidden", "false");
    if (els.archivedProjectsModal && typeof els.archivedProjectsModal.focus === "function") {
      els.archivedProjectsModal.focus();
    }
    const items = await fetchArchivedProjectsCount();
    renderArchivedProjectsList(items);
  }

  async function fetchProjectOverview(projectName) {
    state.projectModalRequestSeq += 1;
    const reqSeq = state.projectModalRequestSeq;
    state.projectModalLoading = true;
    state.projectModalError = null;
    renderProjectModalLoading(projectName);

    try {
      const response = await fetch(`/api/projects/${encodeURIComponent(projectName)}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        let detail = `HTTP ${response.status}`;
        try {
          const errPayload = await response.json();
          if (errPayload && typeof errPayload.detail === "string" && errPayload.detail.trim()) {
            detail = errPayload.detail.trim();
          }
        } catch (_parseErr) {
          // Ignore non-JSON error payloads
        }
        throw new Error(detail);
      }
      const data = await response.json();
      if (reqSeq !== state.projectModalRequestSeq || !state.projectModalOpen) {
        return;
      }
      state.projectModalLoading = false;
      state.projectModalData = data;
      renderProjectModalData(data);
    } catch (err) {
      if (reqSeq !== state.projectModalRequestSeq || !state.projectModalOpen) {
        return;
      }
      state.projectModalLoading = false;
      const message = err instanceof Error ? err.message : "Failed to load project overview.";
      state.projectModalError = message;
      renderProjectModalError(projectName, message);
    }
  }

  function syncModalBodyLock() {
    if (document.body && document.body.classList) {
      const secOpen = Boolean(typeof secAuditUi !== "undefined" && secAuditUi && secAuditUi.modalOpen);
      const refOpen = Boolean(typeof refAuditUi !== "undefined" && refAuditUi && refAuditUi.modalOpen);
      const depsOpen = Boolean(
        state.dependenciesModalOpen || (typeof depsUi !== "undefined" && depsUi && depsUi.open)
      );
      const usageQuotasOpen = Boolean(
        state.usageQuotasModalOpen ||
          (typeof usageQuotasUi !== "undefined" && usageQuotasUi && usageQuotasUi.open)
      );
      const anyOpen = Boolean(
        state.projectModalOpen ||
          state.bossDialogueModalOpen ||
          secOpen ||
          refOpen ||
          depsOpen ||
          usageQuotasOpen
      );
      document.body.classList.toggle("has-open-modal", anyOpen);
    }
  }

  function openProjectOverviewModal(projectName, triggerEl = null) {
    const trimmed = String(projectName || "").trim();
    if (!trimmed || !els.projectOverviewBackdrop || !els.projectOverviewModal) {
      return;
    }
    hideDarkTooltip();
    state.projectModalOpen = true;
    state.projectModalProject = trimmed;
    state.projectModalData = null;
    state.projectModalError = null;
    state.projectModalTriggerEl = triggerEl || document.activeElement || null;

    if (
      !state.projectModalHistoryPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.pushState === "function"
    ) {
      try {
        const prevState =
          window.history.state && typeof window.history.state === "object"
            ? window.history.state
            : {};
        window.history.pushState({ ...prevState, __hqProjectModal: true }, "");
        state.projectModalHistoryPushed = true;
      } catch (_histErr) {
        state.projectModalHistoryPushed = false;
      }
    }

    els.projectOverviewBackdrop.classList.remove("hidden");
    els.projectOverviewBackdrop.setAttribute("aria-hidden", "false");
    syncModalBodyLock();

    if (els.projectModalClose && typeof els.projectModalClose.focus === "function") {
      els.projectModalClose.focus();
    } else if (typeof els.projectOverviewModal.focus === "function") {
      els.projectOverviewModal.focus();
    }

    void fetchProjectOverview(trimmed);
    if (typeof refreshProjectSecurityAudit === "function") {
      void refreshProjectSecurityAudit(trimmed, { resetReport: true });
    }
    if (typeof loadProjectSecurityAuditLoop === "function") {
      loadProjectSecurityAuditLoop(trimmed);
    }
    if (typeof refreshProjectRefactorAudit === "function") {
      void refreshProjectRefactorAudit(trimmed, { resetReport: true });
    }
    if (typeof loadProjectRefactorAuditLoop === "function") {
      loadProjectRefactorAuditLoop(trimmed);
    }
    if (typeof loadProjectQualityChain === "function") {
      loadProjectQualityChain(trimmed);
    }
    if (typeof updateUberContextPill === "function") {
      updateUberContextPill();
    }
  }

  function closeProjectOverviewModal({ restoreFocus = true, fromPopstate = false } = {}) {
    if (!state.projectModalOpen) {
      return;
    }
    const projectToRestore = state.projectModalProject;
    const prevTrigger = state.projectModalTriggerEl;

    state.projectModalOpen = false;
    state.projectModalProject = null;
    if (typeof stopProjectSecurityAuditPoll === "function") {
      stopProjectSecurityAuditPoll();
    }
    if (typeof teardownSecurityAuditLoopIfClosed === "function") {
      teardownSecurityAuditLoopIfClosed();
    }
    if (typeof stopProjectRefactorAuditPoll === "function") {
      stopProjectRefactorAuditPoll();
    }
    if (typeof teardownRefactorAuditLoopIfClosed === "function") {
      teardownRefactorAuditLoopIfClosed();
    }
    if (typeof teardownProjectQualityChain === "function") {
      teardownProjectQualityChain();
    }
    state.projectModalLoading = false;
    state.projectModalError = null;
    state.projectModalRequestSeq += 1;
    state.projectModalTriggerEl = null;

    if (state.projectModalHistoryPushed) {
      state.projectModalHistoryPushed = false;
      if (
        !fromPopstate &&
        typeof window !== "undefined" &&
        window.history &&
        window.history.state &&
        typeof window.history.state === "object" &&
        window.history.state.__hqProjectModal
      ) {
        if (typeof window.history.back === "function") {
          state.ignoringOverlayPopstate = true;
          try {
            window.history.back();
          } catch (_backErr) {
            state.ignoringOverlayPopstate = false;
          }
        }
      }
    }

    hideDarkTooltip();
    if (els.projectOverviewBackdrop) {
      els.projectOverviewBackdrop.classList.add("hidden");
      els.projectOverviewBackdrop.setAttribute("aria-hidden", "true");
    }
    syncModalBodyLock();
    if (typeof updateUberContextPill === "function") {
      updateUberContextPill();
    }

    if (restoreFocus) {
      if (
        prevTrigger &&
        prevTrigger.isConnected !== false &&
        typeof prevTrigger.focus === "function"
      ) {
        prevTrigger.focus();
      } else if (
        projectToRestore &&
        els.workspacesBody &&
        typeof els.workspacesBody.querySelectorAll === "function"
      ) {
        const cards = els.workspacesBody.querySelectorAll(".workspace-card");
        for (const card of cards) {
          if (
            card &&
            typeof card.getAttribute === "function" &&
            card.getAttribute("data-project") === projectToRestore &&
            typeof card.focus === "function"
          ) {
            card.focus();
            break;
          }
        }
      }
    }
  }

