  /* ========================================================================
     Commit-Aware Outer Quality Chain UI (TKT-0144)
     Full-width WORKFLOW-style graphical chain (Refactor -> Security -> CVE)
     + compact Project Overview control bar with 1-click Boss Retrigger.
     ======================================================================== */

  const QC_POLL_INTERVAL_MS = 4000;
  const QC_STAGE_DEFS = [
    { key: "refactor", label: "Refactor", glyph: "⇄" },
    { key: "security", label: "Security", glyph: "🛡" },
    { key: "cve", label: "CVE Watch", glyph: "📦" },
  ];

  const qualityChainUi = {
    payload: null,
    selectedProject: null,
    busyProjects: new Set(),
    inlineErrors: Object.create(null),
    modalProject: null,
    pollTimerId: null,
    eventsBound: false,
  };

  function _qcShortSha(sha) {
    if (!sha || typeof sha !== "string") {
      return "";
    }
    const clean = sha.trim();
    return clean.length > 7 ? clean.slice(0, 7) : clean;
  }

  function _qcStageInfo(chain, key) {
    if (!chain || !chain.stages || typeof chain.stages !== "object") {
      return { status: "pending", rounds: 0, bounces: 0, summary: null };
    }
    const info = chain.stages[key];
    return info && typeof info === "object"
      ? info
      : { status: "pending", rounds: 0, bounces: 0, summary: null };
  }

  function _qcFormatStaticDuration(startedAt, finishedAt) {
    if (!startedAt || !finishedAt) {
      return "";
    }
    if (typeof computeElapsedSeconds !== "function" || typeof formatCompactElapsed !== "function") {
      return "";
    }
    const sec = computeElapsedSeconds(startedAt, finishedAt);
    if (sec === null || sec === undefined) {
      return "";
    }
    return formatCompactElapsed(sec);
  }

  function _qcFormatChainBadge(chain) {
    if (!chain || typeof chain !== "object") {
      return { text: "Idle", variant: "neutral" };
    }
    const stage = String(chain.stage || "idle").toLowerCase();
    if (chain.running) {
      const stageLabel =
        stage === "security" ? "Security" : stage === "cve" ? "CVE Watch" : "Refactor";
      return { text: `${stageLabel} · Live`, variant: "running" };
    }
    if (stage === "skipped_clean" || chain.is_head_clean) {
      return { text: "HEAD clean ✓", variant: "clean" };
    }
    if (stage === "clean") {
      return { text: "Clean ✓", variant: "clean" };
    }
    if (stage === "failed") {
      return { text: "Failed", variant: "failed" };
    }
    if (stage === "stopped") {
      return { text: "Stopped", variant: "neutral" };
    }
    return { text: "Idle", variant: "neutral" };
  }

  function _qcOpenStageInspector(project, stageKey) {
    if (!project) {
      return;
    }
    if (stageKey === "refactor" && typeof openProjectRefactorAuditReport === "function") {
      void openProjectRefactorAuditReport(project);
    } else if (stageKey === "security" && typeof openProjectSecurityAuditReport === "function") {
      void openProjectSecurityAuditReport(project);
    } else if (stageKey === "cve" && typeof openDependenciesModal === "function") {
      void openDependenciesModal({ project, view: "advisories" });
    }
  }

  function _qcCreateArrowEl() {
    if (typeof createWorkflowForwardArrowSvg === "function") {
      return createWorkflowForwardArrowSvg();
    }
    return el("span", "qc-arrow-fallback", "→");
  }

  function _qcBuildStageNode(chain, def) {
    const info = _qcStageInfo(chain, def.key);
    const status = String(info.status || "pending").toLowerCase();
    const isRunning = Boolean(chain && chain.running && status === "running");
    const wfState =
      status === "done"
        ? "done"
        : isRunning
          ? "active"
          : status === "failed"
            ? "fail"
            : status === "skipped"
              ? "skipped"
              : "pending";

    const node = el(
      "button",
      `wf-node crew-step-node qc-stage-node is-${wfState} is-clickable`
    );
    node.type = "button";
    node.setAttribute("data-qc-stage", def.key);
    node.setAttribute("data-qc-status", status);
    if (wfState === "active") {
      node.setAttribute("aria-current", "step");
    }

    const head = el("span", "wf-node-head");
    const statusGlyph =
      wfState === "done"
        ? "✓"
        : wfState === "active"
          ? "●"
          : wfState === "fail"
            ? "✗"
            : wfState === "skipped"
              ? "✓"
              : "○";
    const glyphSpan = el("span", "wf-node-glyph", statusGlyph);
    glyphSpan.setAttribute("aria-hidden", "true");
    head.appendChild(glyphSpan);
    head.appendChild(el("span", "wf-node-label", `${def.glyph} ${def.label}`));
    node.appendChild(head);

    const statusSpan = el("span", "wf-node-status mono", "Pending");
    if (wfState === "active") {
      const startTs = info.started_at || (chain && chain.started_at) || null;
      if (
        startTs &&
        typeof computeElapsedSeconds === "function" &&
        typeof formatCompactElapsed === "function"
      ) {
        statusSpan.textContent = `Live · ${formatCompactElapsed(computeElapsedSeconds(startTs))}`;
        statusSpan.setAttribute("data-crew-elapsed-run", startTs);
        statusSpan.setAttribute("data-crew-elapsed-prefix", "Live · ");
      } else {
        statusSpan.textContent = "Live";
      }
    } else if (wfState === "done") {
      const dur = _qcFormatStaticDuration(info.started_at, info.finished_at);
      statusSpan.textContent = dur ? `Done · ${dur}` : "Done";
    } else if (wfState === "skipped") {
      statusSpan.textContent = "Skipped · Clean";
    } else if (wfState === "fail") {
      statusSpan.textContent = "Failed";
    }
    node.appendChild(statusSpan);

    const metaParts = [];
    const rounds = Math.max(0, Number(info.rounds) || 0);
    const bounces = Math.max(0, Number(info.bounces) || 0);
    if (rounds > 0 && def.key !== "cve") {
      metaParts.push(`R${rounds}`);
    }
    if (bounces > 0) {
      metaParts.push(`${bounces} ${bounces === 1 ? "bounce" : "bounces"}`);
    }
    if (info.summary && metaParts.length === 0) {
      metaParts.push(String(info.summary));
    }
    if (metaParts.length > 0) {
      node.appendChild(el("span", "qc-node-meta mono", metaParts.join(" · ")));
    }

    const tipLines = [`${def.label} stage (${status})`];
    if (info.summary) {
      tipLines.push(String(info.summary));
    }
    if (rounds > 0 && def.key !== "cve") {
      tipLines.push(`Rounds: ${rounds} · Bounces: ${bounces}`);
    }
    tipLines.push("Click to inspect details");
    if (typeof setCustomTooltip === "function") {
      setCustomTooltip(node, tipLines.join("\n"));
    }
    node.addEventListener("click", () => {
      _qcOpenStageInspector(chain.project, def.key);
    });
    return node;
  }

  function _qcBuildTerminalNode(chain) {
    const stage = String((chain && chain.stage) || "idle").toLowerCase();
    const shortHead = _qcShortSha(chain && chain.head_commit);
    let label = "Clean";
    let wfState = "pending";
    let statusText = "Target";
    let metaText = shortHead ? `HEAD ${shortHead}` : "";

    if (stage === "clean" || stage === "skipped_clean" || (chain && chain.is_head_clean && !chain.running)) {
      wfState = "done";
      statusText = stage === "skipped_clean" ? "HEAD clean ✓" : "Done · Clean";
      metaText = shortHead ? `Verified ${shortHead}` : "Verified";
    } else if (stage === "failed") {
      label = "Failed";
      wfState = "fail";
      statusText = "Blocked";
    } else if (stage === "stopped") {
      label = "Stopped";
      wfState = "pending";
      statusText = "Halted";
    }

    const node = el("div", `wf-node crew-step-node qc-stage-node is-${wfState}`);
    node.tabIndex = 0;
    node.setAttribute("data-qc-stage", "clean");
    node.setAttribute("data-qc-status", stage);

    const head = el("span", "wf-node-head");
    const glyphChar = wfState === "done" ? "✓" : wfState === "fail" ? "✗" : "○";
    const glyphSpan = el("span", "wf-node-glyph", glyphChar);
    glyphSpan.setAttribute("aria-hidden", "true");
    head.appendChild(glyphSpan);
    head.appendChild(el("span", "wf-node-label", label));
    node.appendChild(head);
    node.appendChild(el("span", "wf-node-status mono", statusText));
    if (metaText) {
      node.appendChild(el("span", "qc-node-meta mono", metaText));
    }

    const cleanSha = _qcShortSha(chain && chain.last_clean_chain_commit);
    const tip =
      wfState === "done"
        ? `Quality Chain verified clean${cleanSha ? ` at commit ${cleanSha}` : ""}`
        : cleanSha
          ? `Last clean commit: ${cleanSha}${shortHead ? ` (current HEAD: ${shortHead})` : ""}`
          : "Completes cleanly when Refactor, Security, and CVE Watch all pass";
    if (typeof setCustomTooltip === "function") {
      setCustomTooltip(node, tip);
    }
    return node;
  }

  function buildQualityChainWorkflowGraph(chain) {
    const graphRoot = el("div", "workflow-graph qc-workflow-graph");
    graphRoot.setAttribute("data-qc-graph", "true");
    graphRoot.setAttribute("data-qc-project", String((chain && chain.project) || ""));

    const badge = _qcFormatChainBadge(chain);
    const triggerLabel =
      chain && chain.trigger === "overnight"
        ? "Overnight"
        : chain && chain.trigger === "post_ship"
          ? "Post-Ship"
          : "Manual";
    const shortHead = _qcShortSha(chain && chain.head_commit);

    const header = el("div", "workflow-graph-header");
    const headerLeft = el("div", "workflow-graph-header-left");
    headerLeft.appendChild(el("span", "workflow-graph-title", String((chain && chain.project) || "—")));
    const sep = el("span", "workflow-graph-sep", "·");
    sep.setAttribute("aria-hidden", "true");
    headerLeft.appendChild(sep);
    const metaParts = [badge.text, triggerLabel];
    if (shortHead) {
      metaParts.push(shortHead);
    }
    headerLeft.appendChild(el("span", "workflow-graph-meta mono", metaParts.join(" · ")));
    header.appendChild(headerLeft);
    header.appendChild(el("span", "workflow-graph-hint", "Click stage to inspect"));
    graphRoot.appendChild(header);

    const rail = el("div", "workflow-graph-rail");
    const canvas = el("div", "workflow-graph-canvas");
    const track = el("div", "workflow-graph-track");

    for (let idx = 0; idx < QC_STAGE_DEFS.length; idx += 1) {
      track.appendChild(_qcBuildStageNode(chain, QC_STAGE_DEFS[idx]));
      track.appendChild(_qcCreateArrowEl());
    }
    track.appendChild(_qcBuildTerminalNode(chain));

    canvas.appendChild(track);
    rail.appendChild(canvas);
    graphRoot.appendChild(rail);
    return graphRoot;
  }

  function _qcFindChain(project) {
    const chains =
      qualityChainUi.payload && Array.isArray(qualityChainUi.payload.chains)
        ? qualityChainUi.payload.chains
        : [];
    return chains.find((item) => item && item.project === project) || null;
  }

  function _qcConfigureActionButton(btn, chain, isBusy) {
    if (!btn) {
      return;
    }
    const isRunning = Boolean(chain && chain.running);
    const isClean = Boolean(
      chain &&
        !isRunning &&
        (chain.is_head_clean || chain.stage === "clean" || chain.stage === "skipped_clean")
    );
    btn.disabled = Boolean(isBusy);
    btn.classList.toggle("is-stop", isRunning);
    if (isBusy) {
      btn.textContent = isRunning ? "Stopping…" : "Starting…";
    } else if (isRunning) {
      btn.textContent = "Stop Chain";
    } else if (isClean) {
      btn.textContent = "Retrigger Chain";
    } else {
      btn.textContent = "Run Quality Chain";
    }
    btn.setAttribute("data-qc-mode", isRunning ? "stop" : isClean ? "retrigger" : "run");
    if (typeof setCustomTooltip === "function") {
      const tip = isRunning
        ? "Stop the running Quality Chain and its active stage"
        : isClean
          ? "HEAD is already verified clean — force a full Refactor → Security → CVE re-run"
          : "Run commit-aware Refactor → Security → CVE Watch chain";
      setCustomTooltip(btn, tip);
    }
  }

  function renderQualityChainMeta(payload) {
    const panel = document.getElementById("boss-quality-chain-panel");
    if (!panel) {
      return;
    }
    const chains = payload && Array.isArray(payload.chains) ? payload.chains.filter(Boolean) : [];
    if (chains.length === 0) {
      panel.classList.add("hidden");
      return;
    }
    panel.classList.remove("hidden");

    const activeCount = chains.filter((c) => Boolean(c.running)).length;
    const cleanCount = chains.filter((c) => Boolean(c.is_head_clean)).length;

    const dot = document.getElementById("boss-qc-dot");
    if (dot) {
      dot.classList.toggle("is-live", activeCount > 0);
    }
    const summaryEl = document.getElementById("boss-qc-summary");
    if (summaryEl) {
      summaryEl.textContent =
        activeCount > 0
          ? `${activeCount} running · ${cleanCount}/${chains.length} clean`
          : `${cleanCount}/${chains.length} HEAD clean`;
    }

    let selected =
      chains.find((c) => c.project === qualityChainUi.selectedProject) || chains[0];
    qualityChainUi.selectedProject = selected.project;

    const switcher = document.getElementById("boss-qc-switcher");
    if (switcher) {
      const pills = chains.map((item) => {
        const isSel = item.project === selected.project;
        const badge = _qcFormatChainBadge(item);
        const pill = el("button", `qc-proj-pill${isSel ? " is-selected" : ""}`);
        pill.type = "button";
        pill.setAttribute("aria-pressed", String(isSel));
        pill.setAttribute("data-qc-select-project", item.project);
        const pDot = el("span", `qc-proj-dot is-${badge.variant}`);
        pDot.setAttribute("aria-hidden", "true");
        pill.appendChild(pDot);
        pill.appendChild(el("span", "qc-proj-name", item.project));
        pill.appendChild(el("span", "qc-proj-status-tag mono", badge.text));
        pill.addEventListener("click", () => {
          qualityChainUi.selectedProject = item.project;
          renderQualityChainMeta(qualityChainUi.payload);
        });
        return pill;
      });
      replaceNodeChildren(switcher, ...pills);
    }

    const commitPill = document.getElementById("boss-qc-commit-pill");
    if (commitPill) {
      const badge = _qcFormatChainBadge(selected);
      const sha = _qcShortSha(selected.head_commit);
      if (sha || badge.variant !== "neutral") {
        commitPill.className = `qc-commit-pill mono is-${badge.variant}`;
        commitPill.textContent = sha ? `${sha} · ${badge.text}` : badge.text;
        commitPill.setAttribute("tabindex", "0");
        if (typeof setCustomTooltip === "function") {
          const headDesc = sha ? `${selected.project} @ ${sha}` : selected.project;
          const detail = selected.running
            ? `Quality Chain active (${badge.text}) — Refactor → Security → CVE`
            : selected.is_head_clean
              ? "HEAD verified clean across Refactor → Security → CVE"
              : `Quality Chain status: ${badge.text}`;
          setCustomTooltip(commitPill, `${headDesc}\n${detail}`);
        }
        commitPill.classList.remove("hidden");
      } else {
        commitPill.removeAttribute("tabindex");
        commitPill.classList.add("hidden");
      }
    }

    const actionBtn = document.getElementById("boss-qc-action-btn");
    _qcConfigureActionButton(
      actionBtn,
      selected,
      qualityChainUi.busyProjects.has(selected.project)
    );

    const frame = document.getElementById("boss-qc-graph-frame");
    if (frame) {
      replaceNodeChildren(frame, buildQualityChainWorkflowGraph(selected));
    }

    const alertEl = document.getElementById("boss-qc-alert");
    if (alertEl) {
      const inlineErr = qualityChainUi.inlineErrors[selected.project] || "";
      const errMsg = inlineErr || (selected.last_error ? String(selected.last_error) : "");
      if (errMsg) {
        alertEl.className = "alm-alert is-danger";
        replaceNodeChildren(alertEl, el("span", "alm-alert-text", errMsg));
      } else {
        clearNode(alertEl);
        alertEl.classList.add("hidden");
      }
    }

    if (typeof syncCrewElapsedTicker === "function") {
      syncCrewElapsedTicker();
    }
  }

  function renderProjectModalQualityChain(project) {
    const strip = document.getElementById("project-modal-quality-chain-strip");
    if (!strip || !project) {
      return;
    }
    const chain = _qcFindChain(project) || {
      project,
      running: false,
      stage: "idle",
      is_head_clean: false,
      head_commit: null,
      stages: {},
      last_error: null,
    };
    const badge = _qcFormatChainBadge(chain);
    const badgeEl = document.getElementById("project-modal-qc-badge");
    if (badgeEl) {
      badgeEl.textContent = badge.text;
      badgeEl.className = `ds-mode-chip qc-modal-chip is-${badge.variant}`;
    }

    const commitEl = document.getElementById("project-modal-qc-commit");
    if (commitEl) {
      const sha = _qcShortSha(chain.head_commit);
      commitEl.textContent = sha
        ? `Refactor → Security → CVE · ${sha}`
        : "Refactor → Security → CVE";
    }

    const btn = document.getElementById("project-modal-qc-action-btn");
    _qcConfigureActionButton(btn, chain, qualityChainUi.busyProjects.has(project));

    const subrow = document.getElementById("project-modal-qc-subrow");
    const stagesEl = document.getElementById("project-modal-qc-stages");
    const errEl = document.getElementById("project-modal-qc-error");
    const inlineErr = qualityChainUi.inlineErrors[project] || "";
    const errText = inlineErr || (chain.last_error ? String(chain.last_error) : "");
    const showStages = Boolean(
      chain.running ||
        (chain.stage && chain.stage !== "idle") ||
        chain.is_head_clean
    );

    if (stagesEl && showStages) {
      const pills = QC_STAGE_DEFS.map((def) => {
        const info = _qcStageInfo(chain, def.key);
        const st = String(info.status || "pending").toLowerCase();
        const glyph =
          st === "done" || st === "skipped"
            ? "✓"
            : st === "running"
              ? "●"
              : st === "failed"
                ? "✗"
                : "○";
        const suffix = info.rounds > 0 && def.key !== "cve" ? ` R${info.rounds}` : "";
        return el(
          "span",
          `qc-mini-stage-pill mono is-${st}`,
          `${glyph} ${def.label}${suffix}`
        );
      });
      replaceNodeChildren(stagesEl, ...pills);
    } else if (stagesEl) {
      clearNode(stagesEl);
    }

    if (errEl) {
      if (errText) {
        errEl.textContent = errText;
        errEl.classList.remove("hidden");
      } else {
        errEl.textContent = "";
        errEl.classList.add("hidden");
      }
    }

    if (subrow) {
      subrow.classList.toggle("hidden", !showStages && !errText);
    }
  }

  function applyQualityChainsPayload(payload) {
    if (!payload || typeof payload !== "object") {
      return;
    }
    qualityChainUi.payload = payload;
    renderQualityChainMeta(payload);
    if (qualityChainUi.modalProject) {
      renderProjectModalQualityChain(qualityChainUi.modalProject);
    }
    _qcSyncPolling();
  }

  function _qcSyncPolling() {
    const chains =
      qualityChainUi.payload && Array.isArray(qualityChainUi.payload.chains)
        ? qualityChainUi.payload.chains
        : [];
    const anyRunning = chains.some((c) => c && c.running);
    if (anyRunning && !qualityChainUi.pollTimerId && typeof setInterval === "function") {
      qualityChainUi.pollTimerId = setInterval(() => {
        void fetchQualityChains({ silent: true });
      }, QC_POLL_INTERVAL_MS);
    } else if (!anyRunning && qualityChainUi.pollTimerId && typeof clearInterval === "function") {
      clearInterval(qualityChainUi.pollTimerId);
      qualityChainUi.pollTimerId = null;
    }
  }

  async function fetchQualityChains({ silent = false } = {}) {
    try {
      const resp = await fetch("/api/quality-chains", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!resp.ok) {
        return null;
      }
      const data = await resp.json();
      applyQualityChainsPayload(data);
      return data;
    } catch (err) {
      if (!silent && qualityChainUi.selectedProject) {
        qualityChainUi.inlineErrors[qualityChainUi.selectedProject] =
          err instanceof Error ? err.message : "Unable to load quality chains.";
      }
      return null;
    }
  }

  async function triggerOrStopQualityChain(project) {
    if (!project || qualityChainUi.busyProjects.has(project)) {
      return;
    }
    const existing = _qcFindChain(project);
    const isRunning = Boolean(existing && existing.running);
    const isClean = Boolean(
      existing &&
        !isRunning &&
        (existing.is_head_clean ||
          existing.stage === "clean" ||
          existing.stage === "skipped_clean")
    );

    qualityChainUi.busyProjects.add(project);
    delete qualityChainUi.inlineErrors[project];
    renderQualityChainMeta(qualityChainUi.payload);
    if (qualityChainUi.modalProject === project) {
      renderProjectModalQualityChain(project);
    }

    const encoded = encodeURIComponent(project);
    const url = isRunning
      ? `/api/projects/${encoded}/quality-chain/stop`
      : `/api/projects/${encoded}/quality-chain/start`;
    const fetchOpts = isRunning
      ? { method: "POST", headers: { Accept: "application/json" } }
      : {
          method: "POST",
          headers: {
            Accept: "application/json",
            "Content-Type": "application/json",
          },
          body: JSON.stringify({ force: isClean, trigger: "manual" }),
        };

    try {
      const resp = await fetch(url, fetchOpts);
      const body = await resp.json().catch(() => null);
      if (!resp.ok) {
        throw new Error(
          (body && body.detail) || `Quality Chain request failed (HTTP ${resp.status})`
        );
      }
      await fetchQualityChains({ silent: true });
      if (typeof refreshDashboard === "function") {
        void refreshDashboard();
      }
    } catch (err) {
      qualityChainUi.inlineErrors[project] =
        err instanceof Error ? err.message : "Quality Chain action failed.";
    } finally {
      qualityChainUi.busyProjects.delete(project);
      renderQualityChainMeta(qualityChainUi.payload);
      if (qualityChainUi.modalProject === project) {
        renderProjectModalQualityChain(project);
      }
    }
  }

  function loadProjectQualityChain(project) {
    qualityChainUi.modalProject = project || null;
    if (project) {
      renderProjectModalQualityChain(project);
      void fetchQualityChains({ silent: true });
    }
  }

  function teardownProjectQualityChain() {
    qualityChainUi.modalProject = null;
  }

  function bindQualityChainEvents() {
    if (qualityChainUi.eventsBound) {
      return;
    }
    qualityChainUi.eventsBound = true;

    const bossActionBtn = document.getElementById("boss-qc-action-btn");
    if (bossActionBtn) {
      bossActionBtn.addEventListener("click", () => {
        if (qualityChainUi.selectedProject) {
          void triggerOrStopQualityChain(qualityChainUi.selectedProject);
        }
      });
    }

    const modalActionBtn = document.getElementById("project-modal-qc-action-btn");
    if (modalActionBtn) {
      modalActionBtn.addEventListener("click", () => {
        if (qualityChainUi.modalProject) {
          void triggerOrStopQualityChain(qualityChainUi.modalProject);
        }
      });
    }
  }
