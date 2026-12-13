  /* ========================================================================
     Direct Phone -> Antigravity IDE Bridge Composer (/ide-bridge)
     ======================================================================== */

  const ideBridgeUiState = {
    sending: false,
    bound: false,
  };

  function getIdeBridgeDom() {
    return {
      form: document.getElementById("uber-ide-bridge-form"),
      input: document.getElementById("uber-ide-bridge-input"),
      sendBtn: document.getElementById("uber-ide-bridge-send-btn"),
      handoffBtn: document.getElementById("uber-ide-handoff-btn"),
      statusMeta: document.getElementById("uber-ide-status-meta"),
    };
  }

  function syncUberIdeBridgeUi(payload) {
    const dom = getIdeBridgeDom();
    if (!dom.form || !dom.input || !dom.sendBtn) {
      return;
    }
    const armed = Boolean(
      payload && payload.available && payload.conversation_id && payload.bridge_armed
    );
    dom.form.classList.toggle("hidden", !armed);
    if (dom.handoffBtn) {
      dom.handoffBtn.classList.toggle("hidden", armed);
    }
    const hasText = Boolean(
      typeof dom.input.value === "string" && dom.input.value.trim().length > 0
    );
    dom.sendBtn.disabled = ideBridgeUiState.sending || !armed || !hasText;
    if (armed && dom.statusMeta) {
      const isRunning = payload.status === "running";
      const nextLabel = isRunning ? "Bridge · Live" : "Bridge · Ready";
      if (dom.statusMeta.textContent !== nextLabel) {
        dom.statusMeta.textContent = nextLabel;
      }
      dom.statusMeta.classList.add("is-live");
    }
  }

  async function handleIdeBridgeSubmit(event) {
    if (event && typeof event.preventDefault === "function") {
      event.preventDefault();
    }
    const dom = getIdeBridgeDom();
    if (!dom.input || !dom.sendBtn || ideBridgeUiState.sending) {
      return;
    }
    const payload = ideMirrorState.payload;
    if (!payload || !payload.available || !payload.conversation_id || !payload.bridge_armed) {
      setUberAgentError("IDE Bridge is not armed. Run /ide-bridge in Antigravity IDE first.");
      return;
    }
    const text = typeof dom.input.value === "string" ? dom.input.value.trim() : "";
    if (!text) {
      return;
    }

    ideBridgeUiState.sending = true;
    dom.sendBtn.disabled = true;
    setUberAgentError(null);

    try {
      const response = await fetch("/api/uber-agent/ide-live/send", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({
          conversation_id: payload.conversation_id,
          message: text,
        }),
      });
      let body = null;
      try {
        body = await response.json();
      } catch (_err) {
        body = null;
      }
      if (!response.ok) {
        const detail =
          body && typeof body.detail === "string" && body.detail.trim()
            ? body.detail.trim()
            : `Failed to send to Antigravity IDE (HTTP ${response.status}).`;
        setUberAgentError(detail);
        return;
      }
      dom.input.value = "";
      ideMirrorState.pinnedToBottom = true;
      ideMirrorState.lastThreadSignature = "";
      await fetchUberIdeLiveSession({ silent: true, force: true });
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Network error sending to Antigravity IDE.";
      setUberAgentError(msg);
    } finally {
      ideBridgeUiState.sending = false;
      syncUberIdeBridgeUi(ideMirrorState.payload);
    }
  }

  function bindUberIdeBridgeEvents() {
    const dom = getIdeBridgeDom();
    if (!dom.form || !dom.input || ideBridgeUiState.bound) {
      return;
    }
    ideBridgeUiState.bound = true;
    dom.form.addEventListener("submit", (event) => {
      void handleIdeBridgeSubmit(event);
    });
    dom.input.addEventListener("input", () => {
      syncUberIdeBridgeUi(ideMirrorState.payload);
    });
  }
