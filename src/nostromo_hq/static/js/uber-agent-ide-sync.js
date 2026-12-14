  function renderUberIdeLiveBar(thread, data) {
    if (!thread) {
      return;
    }
    const existing =
      typeof thread.querySelector === "function"
        ? thread.querySelector("#uber-agent-ide-live-bar")
        : null;
    const ideRunning = Boolean(
      data && data.status !== "running" && data.ide_auto_sync && data.ide_live_status === "running"
    );
    if (!ideRunning) {
      if (existing && existing.parentNode === thread) {
        thread.removeChild(existing);
      }
      return;
    }
    const tickerText =
      typeof data.ide_activity_ticker === "string" && data.ide_activity_ticker.trim()
        ? `IDE working… ${data.ide_activity_ticker.trim()}`
        : "IDE working…";
    if (existing) {
      existing.textContent = tickerText;
      return;
    }
    const bar = el("div", "uber-ide-live-bar", tickerText);
    bar.id = "uber-agent-ide-live-bar";
    thread.appendChild(bar);
  }

  function updateUberIdeSyncBadge(current) {
    const btn = els.uberAgentIdeSyncBtn;
    const label = els.uberAgentIdeSyncLabel;
    if (!btn) {
      return;
    }
    const enabled = current ? current.ide_auto_sync !== false : true;
    const ideStatus = (current && current.ide_live_status) || "unavailable";
    const isLive = enabled && ideStatus === "running";
    const linkedTitle = (current && current.ide_linked_title) || "";
    const linkedId = (current && current.ide_linked_conversation_id) || "";
    btn.classList.toggle("is-enabled", enabled);
    btn.classList.toggle("is-paused", !enabled);
    btn.classList.toggle("is-live", isLive);
    btn.setAttribute("aria-pressed", enabled ? "true" : "false");
    if (label) {
      label.textContent = !enabled ? "IDE · Off" : isLive ? "IDE · Live" : "IDE · Auto";
    }
    const sessionDetail = linkedTitle
      ? linkedTitle
      : linkedId
        ? `session ${linkedId.slice(0, 8)}`
        : "no active session";
    const tip = enabled
      ? `Auto-following IDE chat (${sessionDetail}) · Click to pause`
      : "IDE auto-sync paused · Click to resume shared chat";
    setCustomTooltip(btn, tip, "Toggle automatic IDE chat sync");
  }

  async function handleUberIdeAutoSyncToggle() {
    const current = state.uberAgent.stateData;
    const nextEnabled = current ? current.ide_auto_sync === false : true;
    try {
      const response = await fetch("/api/uber-agent/ide-sync/toggle", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({ enabled: nextEnabled }),
      });
      if (!response.ok) {
        setUberAgentError(`Failed to update IDE sync (HTTP ${response.status}).`);
        return;
      }
      const data = await response.json();
      renderUberAgentState(data);
    } catch (err) {
      setUberAgentError(err instanceof Error ? err.message : "Network error updating IDE sync.");
    }
  }
