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

