  function renderBossTicketDetail(detail) {
    if (!els.bossDialogueDetail || !els.bossDialogueEmpty) {
      return;
    }
    if (!detail) {
      state.bossDialoguePendingScrollBehavior = null;
      state.bossDialogueNeedsAnchorOnTabShow = false;
      clearBossSpotlightHighlight();
      if (state.bossDialogueModalOpen) {
        closeBossDialogueModal({ restoreFocus: false, preserveNavigation: true });
      }
      els.bossDialogueDetail.classList.add("hidden");
      els.bossDialogueEmpty.classList.remove("hidden");
      if (els.bossDialogueJumpLatest) {
        els.bossDialogueJumpLatest.classList.add("hidden");
      }
      if (els.bossTicketDescription && typeof els.bossTicketDescription.removeAttribute === "function") {
        els.bossTicketDescription.removeAttribute("data-render-fingerprint");
      }
      if (els.bossDialogueViewport && typeof els.bossDialogueViewport.removeAttribute === "function") {
        els.bossDialogueViewport.removeAttribute("data-rendered-ticket-id");
      }
      if (els.bossDialogueThread && typeof els.bossDialogueThread.removeAttribute === "function") {
        els.bossDialogueThread.removeAttribute("data-render-fingerprint");
        els.bossDialogueThread.removeAttribute("data-rendered-ticket-id");
      }
      if (els.bossWorkflowGraph && typeof els.bossWorkflowGraph.removeAttribute === "function") {
        els.bossWorkflowGraph.removeAttribute("data-render-fingerprint");
        els.bossWorkflowGraph.removeAttribute("data-rendered-ticket-id");
        els.bossWorkflowGraph.removeAttribute("data-bounce-aligned");
      }
      syncBossMobileDetailTicketKey("—");
      renderBossCrewControls(null);
      renderBossDialogueTriageStatus(null);
      if (typeof renderBossEffortAdvisor === "function") {
        renderBossEffortAdvisor(null);
      }
      if (typeof updateUberContextPill === "function") {
        updateUberContextPill();
      }
      return;
    }

    els.bossDialogueEmpty.classList.add("hidden");
    els.bossDialogueDetail.classList.remove("hidden");
    setNotice(els.bossDialogueError, null);
    syncBossMobileDetailTicketKey(detail.ticket_key);
    renderBossCrewControls(detail);
    if (typeof renderBossEffortAdvisor === "function") {
      renderBossEffortAdvisor(detail);
    }
    if (typeof updateUberContextPill === "function") {
      updateUberContextPill();
    }

    els.bossTicketKey.textContent = detail.ticket_key;
    if (els.bossOpenTicketsBtn) {
      if (detail.ticket_key) {
        if (els.bossOpenTicketsBtn.dataset) {
          els.bossOpenTicketsBtn.dataset.ticketKey = detail.ticket_key;
        }
        els.bossOpenTicketsBtn.classList.remove("hidden");
      } else {
        els.bossOpenTicketsBtn.classList.add("hidden");
      }
    }
    els.bossTicketProject.textContent = detail.project;
    els.bossTicketType.textContent = formatTicketTypeLabel(detail.type);
    setBadge(
      els.bossTicketStatus,
      formatTicketStatusLabel(detail.status),
      ticketStatusVariant(detail.status)
    );
    if (els.bossTicketDuration) {
      const durRun = getEffectiveTicketRun(detail);
      const isRunLive = Boolean(durRun && durRun.status === "running");
      let durationLabel = "";
      if (isRunLive && durRun.started_at) {
        const liveSecs = computeElapsedSeconds(durRun.started_at);
        if (liveSecs !== null) {
          durationLabel = `Running · ${formatCompactElapsed(liveSecs)}`;
          els.bossTicketDuration.setAttribute("data-crew-elapsed-run", durRun.started_at);
          els.bossTicketDuration.setAttribute("data-crew-elapsed-prefix", "Running · ");
        }
      } else {
        els.bossTicketDuration.removeAttribute("data-crew-elapsed-run");
        els.bossTicketDuration.removeAttribute("data-crew-elapsed-prefix");
        if (durRun && typeof durRun.total_duration_sec === "number" && durRun.total_duration_sec > 0) {
          durationLabel = `Duration: ${formatCompactElapsed(durRun.total_duration_sec)}`;
        } else if (durRun && durRun.started_at && durRun.finished_at) {
          const secs = computeElapsedSeconds(durRun.started_at, durRun.finished_at);
          if (secs !== null && secs > 0) {
            durationLabel = `Duration: ${formatCompactElapsed(secs)}`;
          }
        } else if (
          String(detail.status || "").trim().toLowerCase() === "done" &&
          detail.created_at &&
          detail.updated_at
        ) {
          const fallbackSecs = computeElapsedSeconds(detail.created_at, detail.updated_at);
          if (fallbackSecs !== null && fallbackSecs > 0) {
            durationLabel = `Duration: ${formatCompactElapsed(fallbackSecs)}`;
          }
        }
      }
      if (durationLabel) {
        els.bossTicketDuration.textContent = durationLabel;
        els.bossTicketDuration.classList.remove("hidden");
        els.bossTicketDuration.classList.toggle("is-live", isRunLive);
      } else {
        els.bossTicketDuration.textContent = "";
        els.bossTicketDuration.classList.add("hidden");
        els.bossTicketDuration.classList.remove("is-live");
      }
      syncCrewElapsedTicker();
    }
    els.bossTicketTitle.textContent = detail.title;

    const branchParts = [];
    if (detail.branch) {
      branchParts.push(`branch: ${detail.branch}`);
    }
    if (detail.commit_hash) {
      branchParts.push(`commit: ${detail.commit_hash}`);
    }
    if (branchParts.length > 0) {
      const nextBranchText = branchParts.join(" · ");
      els.bossTicketBranchRow.classList.remove("hidden");
      if (els.bossTicketBranchRow.textContent !== nextBranchText) {
        els.bossTicketBranchRow.textContent = nextBranchText;
      }
    } else {
      if (els.bossTicketBranchRow.textContent) {
        els.bossTicketBranchRow.textContent = "";
      }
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

    renderBossDialogueTriageStatus(detail);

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

    const threadEl = els.bossDialogueThread;
    const scrollContainer = getBossDialogueScrollContainer();
    const pendingScroll = state.bossDialoguePendingScrollBehavior;
    state.bossDialoguePendingScrollBehavior = null;
    const threadExpanded = Boolean(state.bossThreadExpanded[detail.id]);
    const startIdx =
      !threadExpanded && visibleEntries.length > DEFAULT_BOSS_DIALOGUE_LIMIT
        ? visibleEntries.length - DEFAULT_BOSS_DIALOGUE_LIMIT
        : 0;
    const shownEntries = visibleEntries.length > 0 ? visibleEntries.slice(startIdx) : [];

    const nextThreadFingerprint =
      typeof buildBossDialogueThreadFingerprint === "function"
        ? buildBossDialogueThreadFingerprint(
          detail,
          state.bossDialogueMode,
          threadExpanded,
          visibleEntries.length,
          shownEntries,
          startIdx
        )
        : [
          String(detail.id),
          detail.project || "",
          state.bossDialogueMode || "chat",
          threadExpanded ? "1" : "0",
          String(visibleEntries.length),
          ...shownEntries.map(
            (entry, i) =>
              `${entry.id ?? startIdx + i}|${entry.role || ""}|${entry.kind || ""}|${entry.artifact_path || ""}|${entry.created_at || ""}|${entry.content ?? ""}`
          ),
        ].join("\u0000");

    const prevThreadFingerprint =
      threadEl && typeof threadEl.getAttribute === "function"
        ? threadEl.getAttribute("data-render-fingerprint")
        : null;
    const hasThreadChildren = Boolean(
      threadEl &&
      ((threadEl.children && threadEl.children.length > 0) ||
        (threadEl.childNodes && threadEl.childNodes.length > 0))
    );
    if (prevThreadFingerprint === nextThreadFingerprint && hasThreadChildren) {
      if (typeof clearBossSpotlightHighlight === "function") {
        clearBossSpotlightHighlight();
      }
      if (pendingScroll && pendingScroll.type === "anchor-bottom" && scrollContainer) {
        scrollBossDialogueToBottom(scrollContainer, { smooth: false });
      }
      updateBossDialogueJumpLatest();
      if (state.bossDialogueModalOpen) {
        renderBossDialogueModal(detail);
      }
      return;
    }

    const prevThreadTicketId =
      threadEl && typeof threadEl.getAttribute === "function"
        ? threadEl.getAttribute("data-rendered-ticket-id") || ""
        : "";
    const sameRenderedTicket = prevThreadTicketId === String(detail.id);
    const prevMetrics = getBossDialogueScrollMetrics(scrollContainer);

    if (visibleEntries.length === 0) {
      if (els.bossDialogueDisclosureBar) {
        swapChildren(els.bossDialogueDisclosureBar);
        els.bossDialogueDisclosureBar.classList.add("hidden");
      }
      const emptyLi = el("li", "workload-idle-strip");
      emptyLi.textContent =
        state.bossDialogueMode === "chat"
          ? "No Boss ↔ Author dialogue yet — ask the author about the reasoning below."
          : "No timeline entries recorded yet.";
      swapChildren(threadEl, emptyLi);
      if (threadEl && typeof threadEl.setAttribute === "function") {
        threadEl.setAttribute("data-render-fingerprint", nextThreadFingerprint);
        threadEl.setAttribute("data-rendered-ticket-id", String(detail.id));
      }
      if (els.bossDialogueViewport && typeof els.bossDialogueViewport.setAttribute === "function") {
        els.bossDialogueViewport.setAttribute("data-rendered-ticket-id", String(detail.id));
      }
      if (!sameRenderedTicket && scrollContainer) {
        scrollContainer.scrollTop = 0;
        scrollContainer.scrollLeft = 0;
      }
      if (els.bossDialogueJumpLatest) {
        els.bossDialogueJumpLatest.classList.add("hidden");
      }
      if (state.bossDialogueModalOpen) {
        renderBossDialogueModal(detail);
      }
      return;
    }

    if (els.bossDialogueDisclosureBar) {
      if (visibleEntries.length > DEFAULT_BOSS_DIALOGUE_LIMIT) {
        const hiddenCount = visibleEntries.length - DEFAULT_BOSS_DIALOGUE_LIMIT;
        const threadToggleBtn = el(
          "button",
          "btn-secondary btn-disclosure boss-dialogue-disclosure-btn",
          threadExpanded
            ? `Show latest ${DEFAULT_BOSS_DIALOGUE_LIMIT}`
            : `Earlier messages (${hiddenCount})`
        );
        threadToggleBtn.type = "button";
        threadToggleBtn.setAttribute("aria-expanded", String(threadExpanded));
        threadToggleBtn.addEventListener("click", () => {
          const expanding = !state.bossThreadExpanded[detail.id];
          const activeContainer = getBossDialogueScrollContainer();
          if (expanding && activeContainer) {
            const beforeMetrics = getBossDialogueScrollMetrics(activeContainer);
            state.bossDialoguePendingScrollBehavior = {
              type: "preserve-prepend-anchor",
              prevScrollHeight: beforeMetrics.scrollHeight,
              prevScrollTop: beforeMetrics.scrollTop,
            };
          } else {
            state.bossDialoguePendingScrollBehavior = { type: "anchor-bottom" };
          }
          state.bossThreadExpanded[detail.id] = expanding;
          if (state.selectedBossTicketDetail) {
            renderBossTicketDetail(state.selectedBossTicketDetail);
          }
        });
        if (typeof document.createDocumentFragment === "function") {
          const discFrag = document.createDocumentFragment();
          discFrag.appendChild(threadToggleBtn);
          swapChildren(els.bossDialogueDisclosureBar, discFrag);
        } else {
          swapChildren(els.bossDialogueDisclosureBar, threadToggleBtn);
        }
        els.bossDialogueDisclosureBar.classList.remove("hidden");
      } else {
        swapChildren(els.bossDialogueDisclosureBar);
        els.bossDialogueDisclosureBar.classList.add("hidden");
      }
    }

    const threadFrag =
      typeof document.createDocumentFragment === "function"
        ? document.createDocumentFragment()
        : null;
    const threadNodes = [];
    for (let i = 0; i < shownEntries.length; i += 1) {
      const entry = shownEntries[i];
      const origIdx = startIdx + i;
      const entryKey = `ticket-msg|${detail.id}|${entry.id ?? origIdx}|${entry.created_at || ""}`;
      const roleClass =
        entry.role === "boss" ? "is-boss" : entry.role === "user" ? "is-user" : "";
      const li = el("li", `boss-dialogue-msg ${roleClass}`.trim());
      li.setAttribute("data-context-entry-key", entryKey);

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
          key: entryKey,
          bodyClass: "boss-dialogue-msg-body",
          noteIdPrefix: "boss-msg",
          project: detail.project || "",
        })
      );
      if (threadFrag) {
        threadFrag.appendChild(li);
      } else {
        threadNodes.push(li);
      }
    }

    if (threadFrag) {
      swapChildren(threadEl, threadFrag);
    } else {
      swapChildren(threadEl, ...threadNodes);
    }
    if (threadEl && typeof threadEl.setAttribute === "function") {
      threadEl.setAttribute("data-render-fingerprint", nextThreadFingerprint);
      threadEl.setAttribute("data-rendered-ticket-id", String(detail.id));
    }
    if (els.bossDialogueViewport && typeof els.bossDialogueViewport.setAttribute === "function") {
      els.bossDialogueViewport.setAttribute("data-rendered-ticket-id", String(detail.id));
    }

    if (scrollContainer) {
      if (pendingScroll && pendingScroll.type === "spotlight") {
        // Spotlight jump will scroll the target entry into view without bottom override.
      } else if (pendingScroll && pendingScroll.type === "preserve-prepend-anchor") {
        const nextMetrics = getBossDialogueScrollMetrics(scrollContainer);
        const heightDelta = Math.max(0, nextMetrics.scrollHeight - pendingScroll.prevScrollHeight);
        scrollContainer.scrollTop = Math.max(0, pendingScroll.prevScrollTop + heightDelta);
        scrollContainer.scrollLeft = prevMetrics.scrollLeft;
        if (scrollContainer.dataset) {
          scrollContainer.dataset.scrollAutoFollowed = "1";
        }
      } else if ((pendingScroll && pendingScroll.type === "anchor-bottom") || !sameRenderedTicket) {
        const nextMetrics = getBossDialogueScrollMetrics(scrollContainer);
        scrollBossDialogueToBottom(scrollContainer, { smooth: false });
        scrollContainer.scrollLeft = 0;
        if (
          scrollContainer === els.bossDialogueViewport &&
          (state.activeTab !== "boss" || !nextMetrics.hasLayoutMetrics)
        ) {
          state.bossDialogueNeedsAnchorOnTabShow = true;
        } else {
          state.bossDialogueNeedsAnchorOnTabShow = false;
        }
      } else {
        const wasPinnedToBottom =
          prevMetrics.hasLayoutMetrics &&
          prevMetrics.distanceFromBottom <= BOSS_DIALOGUE_AUTO_FOLLOW_THRESHOLD_PX;
        if (wasPinnedToBottom) {
          scrollBossDialogueToBottom(scrollContainer, { smooth: false });
        } else {
          scrollContainer.scrollTop = prevMetrics.scrollTop;
          scrollContainer.scrollLeft = prevMetrics.scrollLeft;
        }
      }
    }
    updateBossDialogueJumpLatest();
    if (state.bossDialogueModalOpen) {
      renderBossDialogueModal(detail);
    }
  }

  function scrollBossDesktopDetailIntoView() {
    if (isMobileBossViewport() || state.activeTab !== "boss") {
      return;
    }
    const detailVisible = Boolean(
      els.bossDialogueDetail && !els.bossDialogueDetail.classList.contains("hidden")
    );
    const headerEl =
      detailVisible && typeof els.bossDialogueDetail.querySelector === "function"
        ? els.bossDialogueDetail.querySelector(".boss-dialogue-header")
        : null;
    const scrollTarget =
      (detailVisible ? els.bossDialogueDetail : null) || headerEl || els.bossTicketsPanel;
    if (scrollTarget && typeof scrollTarget.scrollIntoView === "function") {
      scrollTarget.scrollIntoView({
        behavior: getScrollBehavior(),
        block: "start",
      });
    }
  }

  function findTicketByKeyInList(ticketKey) {
    const normalized = normalizeTicketKey(ticketKey);
    if (!normalized) {
      return null;
    }
    const allTickets =
      state.latestTickets && Array.isArray(state.latestTickets.tickets)
        ? state.latestTickets.tickets
        : [];
    return allTickets.find((t) => normalizeTicketKey(t.ticket_key) === normalized) || null;
  }

  async function selectBossTicket(
    ticketId,
    {
      openMobileDetail = false,
      scrollToDetail = false,
      scrollDesktopDetail = false,
      ticketKey = "",
    } = {}
  ) {
    const isTicketSwitch =
      state.selectedBossTicketId === null ||
      String(state.selectedBossTicketId) !== String(ticketId);
    state.bossTicketRequestSeq += 1;
    const requestSeq = state.bossTicketRequestSeq;
    state.selectedBossTicketId = ticketId;

    const resolvedKey = resolveBossTicketKey(ticketId, ticketKey);

    if (isTicketSwitch) {
      state.bossRerunDoneConfirmTicketId = null;
      state.bossDialoguePendingScrollBehavior = { type: "anchor-bottom" };
      clearBossSpotlightHighlight();
      if (state.bossDialogueModalOpen) {
        closeBossDialogueModal({ restoreFocus: false, preserveNavigation: true });
      }
      clearTransientReopenNotices(ticketId);
      state.selectedBossTicketDetail = null;
      if (els.bossDialogueDetail) {
        els.bossDialogueDetail.classList.add("hidden");
      }
      if (els.bossDialogueEmpty) {
        els.bossDialogueEmpty.classList.remove("hidden");
      }
      if (els.bossDialogueJumpLatest) {
        els.bossDialogueJumpLatest.classList.add("hidden");
      }
      if (els.bossTicketDescription) {
        els.bossTicketDescription.scrollTop = 0;
        els.bossTicketDescription.scrollLeft = 0;
        if (typeof els.bossTicketDescription.removeAttribute === "function") {
          els.bossTicketDescription.removeAttribute("data-render-fingerprint");
        }
      }
      if (els.bossDialogueViewport) {
        els.bossDialogueViewport.scrollTop = 0;
        els.bossDialogueViewport.scrollLeft = 0;
        if (typeof els.bossDialogueViewport.removeAttribute === "function") {
          els.bossDialogueViewport.removeAttribute("data-rendered-ticket-id");
        }
      }
      if (els.bossDialogueThread) {
        els.bossDialogueThread.scrollTop = 0;
        els.bossDialogueThread.scrollLeft = 0;
        if (typeof els.bossDialogueThread.removeAttribute === "function") {
          els.bossDialogueThread.removeAttribute("data-render-fingerprint");
          els.bossDialogueThread.removeAttribute("data-rendered-ticket-id");
        }
      }
      if (els.bossWorkflowGraph) {
        const prevRail =
          typeof els.bossWorkflowGraph.querySelector === "function"
            ? els.bossWorkflowGraph.querySelector(".workflow-graph-rail")
            : null;
        if (prevRail) {
          prevRail.scrollLeft = 0;
        }
        if (typeof els.bossWorkflowGraph.removeAttribute === "function") {
          els.bossWorkflowGraph.removeAttribute("data-render-fingerprint");
          els.bossWorkflowGraph.removeAttribute("data-rendered-ticket-id");
          els.bossWorkflowGraph.removeAttribute("data-bounce-aligned");
        }
      }
      renderBossCrewControls(null);
      renderBossDialogueTriageStatus(null);
      if (els.bossDialogueRole) {
        els.bossDialogueRole.value = "user";
      }
      setBossComposerMode("write");
      syncBossCrewNotice({ id: ticketId });
    }
    const detailHiddenBeforeFetch = Boolean(
      els.bossDialogueDetail && els.bossDialogueDetail.classList.contains("hidden")
    );
    clearBossDetailFetchErrorNotice();
    if (openMobileDetail && isMobileBossViewport()) {
      setBossMobileView("detail", {
        scroll: scrollToDetail,
        ticketKey: resolvedKey,
      });
    } else {
      syncBossMobileDetailTicketKey(resolvedKey);
    }
    if (state.latestTickets) {
      renderBossTicketList(state.latestTickets);
    }
    if (state.latestCrew) {
      renderBossActiveCrews(state.latestCrew);
    }
    if (scrollDesktopDetail && !isMobileBossViewport() && !detailHiddenBeforeFetch) {
      scrollBossDesktopDetailIntoView();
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
      clearBossDetailFetchErrorNotice();
      const scrollSnap =
        !isTicketSwitch && typeof snapshotScrollPositions === "function"
          ? snapshotScrollPositions()
          : null;
      state.selectedBossTicketDetail = detail;
      renderBossTicketDetail(detail);
      if (state.latestCrew) {
        renderBossActiveCrews(state.latestCrew);
      }
      if (scrollSnap && typeof restoreScrollPositions === "function") {
        restoreScrollPositions(scrollSnap);
      }
      if (
        (isTicketSwitch || detailHiddenBeforeFetch) &&
        openMobileDetail &&
        scrollToDetail &&
        isMobileBossViewport() &&
        state.bossMobileView === "detail"
      ) {
        scrollBossMobileDetailIntoView();
      } else if (
        (isTicketSwitch || detailHiddenBeforeFetch) &&
        scrollDesktopDetail &&
        !isMobileBossViewport()
      ) {
        scrollBossDesktopDetailIntoView();
      }
    } catch (err) {
      if (
        requestSeq !== state.bossTicketRequestSeq ||
        String(state.selectedBossTicketId) !== String(ticketId)
      ) {
        return;
      }
      const message = err instanceof Error ? err.message : "Failed to load ticket details";
      setNotice(els.bossDialogueError, message, true);
      const detailHidden = Boolean(
        els.bossDialogueDetail && els.bossDialogueDetail.classList.contains("hidden")
      );
      const inMobileDetail = isMobileBossViewport() && state.bossMobileView === "detail";
      if (detailHidden && (inMobileDetail || !isMobileBossViewport())) {
        state.bossDetailFetchError = message;
        setNotice(els.bossTicketsNotice, message, true);
      }
    }
  }

  async function navigateToTicketKey(
    rawTicketKey,
    { updateHash = true, scrollToDetail = true, pushHistory = true } = {}
  ) {
    const ticketKey = normalizeTicketKey(rawTicketKey);
    if (!RUN_NOTE_TICKET_RE.test(ticketKey)) {
      return;
    }
    hideDarkTooltip();
    if (state.bossDialogueModalOpen) {
      closeBossDialogueModal({ restoreFocus: false, preserveNavigation: true });
    }
    const uberWasOpen = Boolean(state.uberAgent && state.uberAgent.open);
    if (uberWasOpen) {
      if (
        typeof isMobileUberViewport === "function" &&
        isMobileUberViewport() &&
        typeof closeUberAgentDrawer === "function"
      ) {
        closeUberAgentDrawer({ restoreFocus: false, preserveNavigation: true });
      } else {
        state.uberAgent.navigatedWhileOpen = true;
      }
    }
    setActiveTab("boss", { updateHash: false });
    if (updateHash) {
      syncUrlHash(`#boss/${ticketKey}`, { push: Boolean(pushHistory && !uberWasOpen) });
    }

    if (!state.latestTickets) {
      state.pendingDeepLinkTicketKey = ticketKey;
      return;
    }

    state.pendingDeepLinkTicketKey = null;
    const matched = findTicketByKeyInList(ticketKey);
    if (matched) {
      if (state.bossTicketProjectFilter && matched.project !== state.bossTicketProjectFilter) {
        state.bossTicketProjectFilter = "";
      }
      if (state.bossTicketStatusFilter && matched.status !== state.bossTicketStatusFilter) {
        state.bossTicketStatusFilter = "";
      }
      const allTickets = Array.isArray(state.latestTickets.tickets)
        ? state.latestTickets.tickets
        : [];
      const idx = allTickets.findIndex((t) => String(t.id) === String(matched.id));
      if (idx >= DEFAULT_BOSS_TICKETS_LIMIT) {
        state.bossTicketsExpanded = true;
      }
      await selectBossTicket(matched.id, {
        openMobileDetail: true,
        scrollToDetail,
        scrollDesktopDetail: scrollToDetail,
        ticketKey: matched.ticket_key || ticketKey,
      });
      return;
    }

    state.bossTicketRequestSeq += 1;
    const requestSeq = state.bossTicketRequestSeq;
    clearBossDetailFetchErrorNotice();
    try {
      const response = await fetch(`/api/tickets/${encodeURIComponent(ticketKey)}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      const detail = await response.json();
      if (requestSeq !== state.bossTicketRequestSeq) {
        return;
      }
      if (!detail || detail.id === undefined || detail.id === null) {
        throw new Error("Invalid ticket detail payload");
      }
      clearBossDetailFetchErrorNotice();
      state.selectedBossTicketId = detail.id;
      state.selectedBossTicketDetail = detail;
      renderBossTicketDetail(detail);
      if (state.latestTickets) {
        renderBossTicketList(state.latestTickets);
      }
      if (state.latestCrew) {
        renderBossActiveCrews(state.latestCrew);
      }
      if (isMobileBossViewport()) {
        setBossMobileView("detail", {
          scroll: scrollToDetail,
          ticketKey: detail.ticket_key || ticketKey,
        });
      } else if (scrollToDetail) {
        scrollBossDesktopDetailIntoView();
      }
    } catch (_err) {
      if (requestSeq !== state.bossTicketRequestSeq) {
        return;
      }
      const notFoundMsg = `Ticket ${ticketKey} was not found in nostromo-tickets.`;
      state.bossDetailFetchError = notFoundMsg;
      if (els.bossTicketsNotice) {
        setNotice(els.bossTicketsNotice, notFoundMsg, false);
      }
    }
  }

