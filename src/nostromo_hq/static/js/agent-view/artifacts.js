  function _applyArtifactPreviewMode(opts, nextMode) {
    const {
      agent, scaffold, activeArtifact, artifactHeader, artifactBody,
      renderedModeBtn, rawModeBtn, findDirectChildByClass, computePreviewFp,
    } = opts;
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
    const latestArtifact = scaffold.latestArtifact || activeArtifact;
    const previewNode = findDirectChildByClass(artifactBody, "artifact-preview");
    if (previewNode && previewNode.getAttribute("data-preview-mode") !== resolvedMode) {
      const nextPreview = createArtifactPreviewElement(latestArtifact, resolvedMode);
      const nextFp = computePreviewFp(latestArtifact, resolvedMode);
      if (typeof nextPreview.setAttribute === "function") {
        nextPreview.setAttribute("data-preview-fingerprint", nextFp);
      }
      previewNode.replaceWith(nextPreview);
      if (typeof artifactHeader.setAttribute === "function") {
        artifactHeader.setAttribute(
          "data-header-fingerprint",
          [
            agent.artifact_filename || "",
            String(scaffold.artifactsCount),
            latestArtifact ? latestArtifact.project || "" : "",
            "ok",
            resolvedMode,
          ].join("|")
        );
      }
    }
  }

  function buildArtifactHeaderBar(opts) {
    const { agent, artifacts, activeArtifact, currentPreviewMode } = opts;
    const artifactTitleWrap = el("div", "panel-title-wrap");
    artifactTitleWrap.appendChild(el("h3", "panel-title", `${agent.artifact_filename} Preview`));
    artifactTitleWrap.appendChild(
      el("span", "panel-meta mono", `${artifacts.length} project${artifacts.length === 1 ? "" : "s"}`)
    );

    const artifactHeaderActions = el("div", "artifact-header-actions");
    if (activeArtifact && !activeArtifact.error) {
      const modeToggle = el("div", "artifact-mode-toggle");
      modeToggle.setAttribute("role", "group");
      modeToggle.setAttribute("aria-label", `${agent.artifact_filename} preview display mode`);

      const renderedModeBtn = el(
        "button",
        `artifact-mode-btn${currentPreviewMode === "rendered" ? " is-active" : ""}`,
        "Rendered"
      );
      renderedModeBtn.type = "button";
      renderedModeBtn.setAttribute("data-preview-mode", "rendered");
      renderedModeBtn.setAttribute("aria-pressed", String(currentPreviewMode === "rendered"));

      const rawModeBtn = el(
        "button",
        `artifact-mode-btn${currentPreviewMode === "raw" ? " is-active" : ""}`,
        "Raw"
      );
      rawModeBtn.type = "button";
      rawModeBtn.setAttribute("data-preview-mode", "raw");
      rawModeBtn.setAttribute("aria-pressed", String(currentPreviewMode === "raw"));

      modeToggle.appendChild(renderedModeBtn);
      modeToggle.appendChild(rawModeBtn);

      const isLarge = state.textSize === "large";
      const reportTextSizeBtn = el(
        "button",
        `btn-ghost text-size-btn js-text-size-toggle${isLarge ? " is-active" : ""}`,
        isLarge ? "A−" : "A+"
      );
      reportTextSizeBtn.type = "button";
      reportTextSizeBtn.setAttribute("aria-pressed", String(isLarge));
      reportTextSizeBtn.setAttribute(
        "aria-label",
        isLarge ? "Use standard reading text size" : "Use larger reading text size"
      );
      reportTextSizeBtn.setAttribute(
        "data-tooltip",
        isLarge ? "Switch back to standard reading size" : "Enlarge reading text"
      );
      reportTextSizeBtn.addEventListener("click", () => {
        if (typeof toggleHqTextSize === "function") toggleHqTextSize();
      });
      artifactHeaderActions.appendChild(reportTextSizeBtn);
      artifactHeaderActions.appendChild(modeToggle);

      const openFullBtn = el("button", "btn-ghost artifact-open-full-btn", "Open Full Report");
      openFullBtn.type = "button";
      openFullBtn.setAttribute("data-open-full-report", "1");
      openFullBtn.setAttribute("aria-haspopup", "dialog");
      openFullBtn.addEventListener("click", () => {
        openReportModal({
          title: `${agent.artifact_filename}${activeArtifact.project ? ` — ${activeArtifact.project}` : ""}`,
          text: getReportFullText(artifactFullTextKey(activeArtifact)) || activeArtifact.preview || "",
          markdown: true,
          trigger: openFullBtn,
          emptyText: "(Empty file)",
        });
      });
      artifactHeaderActions.appendChild(openFullBtn);

      const modeCtx = { ...opts, renderedModeBtn, rawModeBtn };
      renderedModeBtn.addEventListener("click", () => _applyArtifactPreviewMode(modeCtx, "rendered"));
      rawModeBtn.addEventListener("click", () => _applyArtifactPreviewMode(modeCtx, "raw"));
    }

    return { artifactTitleWrap, artifactHeaderActions };
  }

  function buildArtifactSelectorBar(agent, artifacts, activeArtifact) {
    let projectTabs = null;
    if (artifacts.length > 1) {
      projectTabs = el("div", "artifact-project-tabs");
      projectTabs.setAttribute("role", "group");
      projectTabs.setAttribute("aria-label", `Select project for ${agent.artifact_filename}`);
      for (const item of artifacts) {
        const isActive = item.project === activeArtifact.project;
        const btn = el("button", `artifact-project-btn${isActive ? " is-active" : ""}`, item.project);
        btn.type = "button";
        btn.setAttribute("aria-pressed", String(isActive));
        btn.addEventListener("click", () => {
          const prevProj = state.selectedArtifactProject[agent.role];
          state.selectedArtifactProject[agent.role] = item.project;
          const latestAgent =
            (state.latestAgentByRole && state.latestAgentByRole[agent.role]) || agent;
          renderAgentView(latestAgent, { resetPreviewScroll: prevProj !== item.project });
        });
        projectTabs.appendChild(btn);
      }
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
      metaDetails.push(`${activeArtifact.line_count} lines · ${formatBytes(activeArtifact.size_bytes)}`);
    }
    metaBar.appendChild(el("span", "mono", metaDetails.join(" · ")));

    if (!projectTabs) return metaBar;
    const toolbarRow = el("div", "artifact-toolbar-row");
    toolbarRow.appendChild(projectTabs);
    toolbarRow.appendChild(metaBar);
    return toolbarRow;
  }

  function buildArtifactScreenshotsDisclosure(agent, activeArtifact) {
    const relatedFiles = Array.isArray(activeArtifact.related_files)
      ? activeArtifact.related_files
      : [];
    if (relatedFiles.length === 0) return null;

    const screenshotsRow = el("div", "board-files-row artifact-screenshots-row");
    const expandKey = `${agent.role}:${activeArtifact.project}`;
    const details = el("details", "board-files-disclosure artifact-screenshots-disclosure");
    if (state.artifactScreenshotsExpanded[expandKey]) details.open = true;
    details.addEventListener("toggle", () => {
      state.artifactScreenshotsExpanded[expandKey] = details.open;
    });

    const summary = el("summary", "board-files-summary artifact-screenshots-summary");
    summary.appendChild(el("span", "board-label", "Screenshots"));
    summary.appendChild(document.createTextNode(" "));
    const countText = relatedFiles.length === 1 ? "(1 file)" : `(${relatedFiles.length} files)`;
    summary.appendChild(el("span", "artifact-screenshots-count mono", countText));
    details.appendChild(summary);

    const filesList = el("ul", "board-files-list artifact-screenshots-list mono");
    const projectName = String(activeArtifact.project || "").trim();
    const galleryItems = relatedFiles.map((filePath) => {
      const rawPath = String(filePath);
      const relName = rawPath.replace(/^screenshots\//, "");
      const encodedRel = relName.split("/").filter(Boolean).map(encodeURIComponent).join("/");
      const isImage = Boolean(projectName && encodedRel && /\.(png|jpe?g|webp|gif)$/i.test(relName));
      return {
        filePath: rawPath,
        label: relName || rawPath,
        url: isImage ? `/api/projects/${encodeURIComponent(projectName)}/screenshots/${encodedRel}` : "",
      };
    });
    const imageItems = galleryItems.filter((item) => Boolean(item.url));

    galleryItems.forEach((item) => {
      const li = el("li", "", item.filePath);
      if (item.url) {
        const imgIdx = imageItems.indexOf(item);
        if (li.classList && typeof li.classList.add === "function") li.classList.add("is-clickable");
        if (typeof li.setAttribute === "function") {
          li.setAttribute("role", "button");
          li.setAttribute("tabindex", "0");
        }
        if (typeof li.addEventListener === "function") {
          li.addEventListener("click", () => {
            openBoardScreenshotLightbox(projectName, imageItems, imgIdx >= 0 ? imgIdx : 0, li);
          });
        }
      }
      filesList.appendChild(li);
    });
    details.appendChild(filesList);
    screenshotsRow.appendChild(details);

    if (imageItems.length > 0) {
      const galleryBtn = el(
        "button",
        "artifact-screenshots-gallery-btn",
        `View Gallery (${imageItems.length})`
      );
      galleryBtn.type = "button";
      galleryBtn.addEventListener("click", () => {
        openBoardScreenshotLightbox(projectName, imageItems, 0, galleryBtn);
      });
      screenshotsRow.appendChild(galleryBtn);
    }
    return screenshotsRow;
  }

  function _buildArtifactChromeNodes(agent, artifacts, activeArtifact) {
    const nodes = [buildArtifactSelectorBar(agent, artifacts, activeArtifact)];
    const screenshotsRow = buildArtifactScreenshotsDisclosure(agent, activeArtifact);
    if (screenshotsRow) nodes.push(screenshotsRow);
    return nodes;
  }

  function buildArtifactPreviewBody(opts) {
    const {
      agent, artifacts, activeArtifact, currentPreviewMode, hasLiveScaffold,
      artifactBody, resetPreviewScroll, swapChildren, findDirectChildByClass, computePreviewFp,
    } = opts;

    if (artifacts.length === 0) {
      const prevBodyFp =
        hasLiveScaffold && typeof artifactBody.getAttribute === "function"
          ? artifactBody.getAttribute("data-preview-fingerprint")
          : null;
      const emptyFp = `empty|${agent.artifact_filename || ""}`;
      if (!hasLiveScaffold || prevBodyFp !== emptyFp) {
        const emptyDoc = el("div", "empty-state");
        emptyDoc.appendChild(el("span", "badge badge-neutral", "No Document"));
        emptyDoc.appendChild(
          el("span", "empty-state-title", `No workspace project currently has .agent-board/${agent.artifact_filename}`)
        );
        swapChildren(artifactBody, emptyDoc);
        if (typeof artifactBody.setAttribute === "function") {
          artifactBody.setAttribute("data-preview-fingerprint", emptyFp);
          artifactBody.setAttribute("data-chrome-fingerprint", "");
        }
      }
      return { activePreviewNode: null, previewWasReusedInPlace: false };
    }

    const relatedFiles = Array.isArray(activeArtifact.related_files)
      ? activeArtifact.related_files
      : [];
    const nextPreviewFingerprint = computePreviewFp(activeArtifact, currentPreviewMode);
    const nextChromeFingerprint = JSON.stringify([
      artifacts.map((a) => a.project || ""),
      activeArtifact.project || "",
      activeArtifact.relative_path || "",
      Boolean(activeArtifact.truncated),
      activeArtifact.updated_at || "",
      activeArtifact.line_count ?? null,
      activeArtifact.size_bytes ?? null,
      relatedFiles,
      Boolean(state.artifactScreenshotsExpanded[`${agent.role}:${activeArtifact.project}`]),
    ]);

    const livePreview = hasLiveScaffold
      ? findDirectChildByClass(artifactBody, "artifact-preview")
      : null;
    const livePreviewFp =
      livePreview && typeof livePreview.getAttribute === "function"
        ? livePreview.getAttribute("data-preview-fingerprint")
        : null;

    if (hasLiveScaffold && !activeArtifact.error && livePreview && livePreviewFp === nextPreviewFingerprint) {
      const prevChromeFp =
        typeof artifactBody.getAttribute === "function"
          ? artifactBody.getAttribute("data-chrome-fingerprint")
          : null;
      if (
        prevChromeFp !== nextChromeFingerprint &&
        typeof artifactBody.insertBefore === "function" &&
        typeof artifactBody.removeChild === "function"
      ) {
        while (artifactBody.firstChild && artifactBody.firstChild !== livePreview) {
          artifactBody.removeChild(artifactBody.firstChild);
        }
        const chromeNodes = _buildArtifactChromeNodes(agent, artifacts, activeArtifact);
        if (typeof document.createDocumentFragment === "function") {
          const chromeFrag = document.createDocumentFragment();
          for (const node of chromeNodes) chromeFrag.appendChild(node);
          artifactBody.insertBefore(chromeFrag, livePreview);
        } else {
          for (const node of chromeNodes) artifactBody.insertBefore(node, livePreview);
        }
        if (typeof artifactBody.setAttribute === "function") {
          artifactBody.setAttribute("data-chrome-fingerprint", nextChromeFingerprint);
        }
      }
      if (resetPreviewScroll) {
        livePreview.scrollTop = 0;
        livePreview.scrollLeft = 0;
      }
      return { activePreviewNode: livePreview, previewWasReusedInPlace: true };
    }

    const bodyNodes = [..._buildArtifactChromeNodes(agent, artifacts, activeArtifact)];
    let activePreviewNode = null;
    if (activeArtifact.error) {
      bodyNodes.push(el("div", "alert-banner alert-danger", activeArtifact.error));
    } else {
      const previewNode = createArtifactPreviewElement(activeArtifact, currentPreviewMode);
      if (typeof previewNode.setAttribute === "function") {
        previewNode.setAttribute("data-preview-fingerprint", nextPreviewFingerprint);
      }
      activePreviewNode = previewNode;
      bodyNodes.push(previewNode);
    }
    if (typeof document.createDocumentFragment === "function") {
      const bodyFrag = document.createDocumentFragment();
      for (const node of bodyNodes) bodyFrag.appendChild(node);
      swapChildren(artifactBody, bodyFrag);
    } else {
      swapChildren(artifactBody, ...bodyNodes);
    }
    if (typeof artifactBody.setAttribute === "function") {
      artifactBody.setAttribute("data-preview-fingerprint", nextPreviewFingerprint);
      artifactBody.setAttribute("data-chrome-fingerprint", nextChromeFingerprint);
    }
    return { activePreviewNode, previewWasReusedInPlace: false };
  }

  function renderAgentArtifactsPanel(ctx) {
    const { agent, hasLiveScaffold, scaffold, artifactHeader, artifactBody, resetPreviewScroll } = ctx;
    const swapChildren =
      ctx.swapChildren ||
      (typeof swapAgentViewChildren === "function" ? swapAgentViewChildren : replaceNodeChildren);
    const findDirectChildByClass =
      ctx.findDirectChildByClass ||
      (typeof findAgentViewChildByClass === "function" ? findAgentViewChildByClass : () => null);
    const computePreviewFp =
      ctx.computePreviewFp ||
      (typeof computeAgentPreviewFingerprint === "function"
        ? computeAgentPreviewFingerprint
        : (artifact, mode) =>
            typeof buildArtifactPreviewFingerprint === "function"
              ? buildArtifactPreviewFingerprint(artifact, mode)
              : "");

    const artifacts = agent.artifacts || [];
    let activeArtifact = null;
    if (artifacts.length > 0) {
      const preferredProject = state.selectedArtifactProject[agent.role];
      activeArtifact = artifacts.find((item) => item.project === preferredProject) || artifacts[0];
      state.selectedArtifactProject[agent.role] = activeArtifact.project;
    }

    const currentPreviewMode = getArtifactPreviewMode(agent.role);
    scaffold.latestArtifact = activeArtifact;
    scaffold.artifactsCount = artifacts.length;

    const nextHeaderFingerprint = [
      agent.artifact_filename || "",
      String(artifacts.length),
      activeArtifact ? activeArtifact.project || "" : "",
      activeArtifact && activeArtifact.error ? "err" : activeArtifact ? "ok" : "none",
      currentPreviewMode,
    ].join("|");
    const prevHeaderFingerprint =
      hasLiveScaffold && typeof artifactHeader.getAttribute === "function"
        ? artifactHeader.getAttribute("data-header-fingerprint")
        : null;

    if (!hasLiveScaffold || prevHeaderFingerprint !== nextHeaderFingerprint) {
      const { artifactTitleWrap, artifactHeaderActions } = buildArtifactHeaderBar({
        agent, artifacts, activeArtifact, currentPreviewMode, scaffold,
        artifactHeader, artifactBody, findDirectChildByClass, computePreviewFp,
      });
      if (typeof document.createDocumentFragment === "function") {
        const hdrFrag = document.createDocumentFragment();
        hdrFrag.appendChild(artifactTitleWrap);
        if (artifactHeaderActions.childNodes.length > 0) hdrFrag.appendChild(artifactHeaderActions);
        swapChildren(artifactHeader, hdrFrag);
      } else if (artifactHeaderActions.childNodes.length > 0) {
        swapChildren(artifactHeader, artifactTitleWrap, artifactHeaderActions);
      } else {
        swapChildren(artifactHeader, artifactTitleWrap);
      }
      if (typeof artifactHeader.setAttribute === "function") {
        artifactHeader.setAttribute("data-header-fingerprint", nextHeaderFingerprint);
      }
    }

    const { activePreviewNode, previewWasReusedInPlace } = buildArtifactPreviewBody({
      agent, artifacts, activeArtifact, currentPreviewMode, hasLiveScaffold,
      artifactBody, resetPreviewScroll, swapChildren, findDirectChildByClass, computePreviewFp,
    });
    return { activeArtifact, currentPreviewMode, activePreviewNode, previewWasReusedInPlace };
  }
