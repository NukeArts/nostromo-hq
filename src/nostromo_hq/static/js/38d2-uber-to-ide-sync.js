  /* ========================================================================
     Uber Chat -> Antigravity IDE Reverse Handoff Button (Option A)
     ======================================================================== */

  const uberToIdeSyncState = {
    busy: false,
    copiedTimerId: null,
    bound: false,
  };

  function getUberToIdeCopyBtn() {
    return document.getElementById("uber-agent-copy-ide-btn");
  }

  function syncUberToIdeCopyButtonVisibility(mode) {
    const btn = getUberToIdeCopyBtn();
    if (!btn) {
      return;
    }
    btn.classList.toggle("hidden", mode === "ide");
  }

  async function handleCopyUberHandoffForIde() {
    const btn = getUberToIdeCopyBtn();
    if (!btn || uberToIdeSyncState.busy) {
      return;
    }
    uberToIdeSyncState.busy = true;
    btn.disabled = true;
    setUberAgentError(null);

    try {
      let response = await fetch("/api/uber-agent/handoff-to-ide", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        setUberAgentError(`Failed to prepare IDE handoff (HTTP ${response.status}).`);
        return;
      }
      let payload = await response.json();
      if (!payload || !payload.available) {
        setUberAgentError("No Uber Chat messages yet to hand off to Antigravity IDE.");
        return;
      }

      if (!payload.handoff_markdown) {
        response = await fetch("/api/uber-agent/handoff-to-ide?full=true", {
          headers: { Accept: "application/json" },
          cache: "no-store",
        });
        if (!response.ok) {
          setUberAgentError(`Failed to prepare full IDE handoff (HTTP ${response.status}).`);
          return;
        }
        payload = await response.json();
      }

      const handoffText =
        payload && typeof payload.handoff_markdown === "string" ? payload.handoff_markdown : "";
      if (!handoffText.trim()) {
        setUberAgentError("No Uber Chat turns available to copy.");
        return;
      }

      const canWriteClipboard =
        typeof navigator !== "undefined" &&
        navigator.clipboard &&
        typeof navigator.clipboard.writeText === "function";

      if (!canWriteClipboard) {
        setUberAgentError(
          "Clipboard requires localhost/HTTPS — run /sync-uber in Antigravity IDE to pull these turns automatically."
        );
        return;
      }

      try {
        await navigator.clipboard.writeText(handoffText);
      } catch (_clipErr) {
        setUberAgentError(
          "Could not access clipboard — run /sync-uber in Antigravity IDE to pull these turns automatically."
        );
        return;
      }

      btn.classList.add("is-copied");
      const copiedTip = "Copied IDE handoff! Paste in IDE or run /sync-uber";
      setCustomTooltip(btn, copiedTip, copiedTip);
      if (uberToIdeSyncState.copiedTimerId !== null) {
        clearTimeout(uberToIdeSyncState.copiedTimerId);
      }
      uberToIdeSyncState.copiedTimerId = setTimeout(() => {
        btn.classList.remove("is-copied");
        const defaultTip = "Copy Uber Chat handoff for IDE (or run /sync-uber)";
        setCustomTooltip(btn, defaultTip, defaultTip);
        uberToIdeSyncState.copiedTimerId = null;
      }, 2000);

      if (payload.last_message_id) {
        try {
          await fetch("/api/uber-agent/handoff-to-ide/ack", {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              Accept: "application/json",
            },
            body: JSON.stringify({ last_message_id: payload.last_message_id }),
          });
        } catch (_ackErr) {
          // Non-fatal: handoff is already on clipboard.
        }
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Network error preparing IDE handoff.";
      setUberAgentError(msg);
    } finally {
      uberToIdeSyncState.busy = false;
      btn.disabled = false;
    }
  }

  function bindUberToIdeSyncEvents() {
    const btn = getUberToIdeCopyBtn();
    if (!btn || uberToIdeSyncState.bound) {
      return;
    }
    uberToIdeSyncState.bound = true;
    btn.addEventListener("click", () => {
      void handleCopyUberHandoffForIde();
    });
  }
