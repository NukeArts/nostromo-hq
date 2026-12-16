  /* ========================================================================
     Design Studio Phase 4: Nano Banana Visual Concept Generator (TKT-0343)
     ======================================================================== */

  function formatConceptElapsed(startedAtMs) {
    const secs = Math.max(0, Math.floor((Date.now() - (startedAtMs || Date.now())) / 1000));
    const mins = Math.floor(secs / 60);
    const rem = secs % 60;
    return `${mins}:${String(rem).padStart(2, "0")}`;
  }

  function stopDesignStudioConceptTimer(ds) {
    const target = ds || state.designStudio;
    if (target && target.conceptTimerId !== null && target.conceptTimerId !== undefined) {
      if (typeof clearInterval === "function") {
        clearInterval(target.conceptTimerId);
      }
      target.conceptTimerId = null;
    }
  }

  function resetDesignStudioConceptState(ds) {
    const target = ds || state.designStudio;
    if (!target) return;
    stopDesignStudioConceptTimer(target);
    target.conceptPrompt = "";
    target.conceptGenerating = false;
    target.conceptStartedAt = 0;
    target.conceptLatestRef = null;
    target.conceptSummary = "";
    target.conceptError = "";
  }

  function _resolveDesignRefUrl(projectName, ref) {
    if (!ref) return "";
    if (typeof ref.url === "string" && ref.url.trim()) return ref.url;
    if (ref.filename) {
      return `/api/projects/${encodeURIComponent(projectName || "")}/design/refs/${encodeURIComponent(ref.filename)}`;
    }
    return "";
  }

  function _openDesignConceptLightboxForRef(ref, triggerEl = null) {
    const ds = state.designStudio;
    if (!ref || !ref.filename || typeof openBoardScreenshotLightbox !== "function") return;
    const refsList = Array.isArray(ds.refs) ? ds.refs : [];
    const items = [];
    let targetIdx = 0;
    for (const item of refsList) {
      if (!item || !item.filename) continue;
      const url = _resolveDesignRefUrl(ds.project, item);
      if (!url) continue;
      if (item.filename === ref.filename) targetIdx = items.length;
      items.push({ url, label: item.filename });
    }
    if (items.length === 0) {
      const url = _resolveDesignRefUrl(ds.project, ref);
      if (!url) return;
      items.push({ url, label: ref.filename });
      targetIdx = 0;
    }
    openBoardScreenshotLightbox(ds.project || "", items, targetIdx, triggerEl);
  }

  function _syncConceptElapsedLabel() {
    const ds = state.designStudio;
    if (!els.dsConceptTimer || !ds.conceptGenerating) return;
    els.dsConceptTimer.textContent = `Generating via Nano Banana… · ${formatConceptElapsed(ds.conceptStartedAt)}`;
  }

  function _renderConceptRefsStrip(ds) {
    if (!els.dsConceptRefsStrip) return;
    const refs = Array.isArray(ds.refs) ? ds.refs.filter((r) => r && r.filename) : [];
    const hasRefs = refs.length > 0;
    els.dsConceptRefsStrip.classList.toggle("hidden", !hasRefs);
    clearNode(els.dsConceptRefsStrip);
    if (!hasRefs) return;

    for (const ref of refs) {
      const item = el("div", "ds-concept-ref-item");
      item.setAttribute("role", "listitem");
      if (ds.conceptLatestRef && ds.conceptLatestRef.filename === ref.filename) {
        item.classList.add("is-current");
      }

      const previewBtn = el("button", "ds-concept-ref-preview-btn");
      previewBtn.type = "button";
      previewBtn.setAttribute("aria-label", `Inspect ${ref.filename} in lightbox`);
      setCustomTooltip(previewBtn, `Inspect ${ref.filename}`);
      const img = el("img", "ds-concept-ref-thumb");
      img.src = _resolveDesignRefUrl(ds.project, ref);
      img.alt = ref.filename;
      img.loading = "lazy";
      const label = el("span", "ds-concept-ref-name mono", ref.filename);
      previewBtn.appendChild(img);
      previewBtn.appendChild(label);
      previewBtn.addEventListener("click", () => _openDesignConceptLightboxForRef(ref, previewBtn));

      const delBtn = el("button", "ds-concept-ref-del-btn", "×");
      delBtn.type = "button";
      delBtn.setAttribute("aria-label", `Delete ${ref.filename}`);
      setCustomTooltip(delBtn, `Remove ${ref.filename}`);
      delBtn.addEventListener("click", () => {
        void deleteDesignStudioRef(ref.filename);
      });

      item.appendChild(previewBtn);
      item.appendChild(delBtn);
      els.dsConceptRefsStrip.appendChild(item);
    }
  }

  function renderDesignStudioConceptPanel() {
    const ds = state.designStudio;
    if (!els.dsConceptPanel) return;

    const isGenerating = Boolean(ds.conceptGenerating);
    const latestRef = ds.conceptLatestRef && ds.conceptLatestRef.filename ? ds.conceptLatestRef : null;
    const hasRefs = Array.isArray(ds.refs) && ds.refs.length > 0;
    const showTray = isGenerating || Boolean(latestRef);
    const hasError = Boolean(ds.conceptError);

    if (els.dsStage) {
      els.dsStage.classList.toggle("is-concept-expanded", showTray || hasRefs || hasError);
    }

    if (els.dsConceptPromptInput && els.dsConceptPromptInput.value !== (ds.conceptPrompt || "")) {
      els.dsConceptPromptInput.value = ds.conceptPrompt || "";
    }
    if (els.dsConceptPromptInput) {
      els.dsConceptPromptInput.disabled = isGenerating;
    }

    if (els.dsConceptGenerateBtn) {
      els.dsConceptGenerateBtn.disabled = isGenerating || Boolean(ds.loading);
      if (isGenerating) {
        els.dsConceptGenerateBtn.textContent = "Generating…";
        els.dsConceptGenerateBtn.classList.add("ds-btn-primary");
        els.dsConceptGenerateBtn.classList.remove("btn-secondary");
      } else if (latestRef) {
        els.dsConceptGenerateBtn.textContent = "Refine / Regenerate";
        els.dsConceptGenerateBtn.classList.remove("ds-btn-primary");
        els.dsConceptGenerateBtn.classList.add("btn-secondary");
      } else if (hasError) {
        els.dsConceptGenerateBtn.textContent = "Retry";
        els.dsConceptGenerateBtn.classList.add("ds-btn-primary");
        els.dsConceptGenerateBtn.classList.remove("btn-secondary");
      } else {
        els.dsConceptGenerateBtn.textContent = "Generate Visual Concept (Nano Banana)";
        els.dsConceptGenerateBtn.classList.add("ds-btn-primary");
        els.dsConceptGenerateBtn.classList.remove("btn-secondary");
      }
    }

    if (els.dsConceptError) {
      els.dsConceptError.classList.toggle("hidden", !hasError);
      els.dsConceptError.textContent = ds.conceptError || "";
    }

    if (els.dsConceptTray) {
      els.dsConceptTray.classList.toggle("hidden", !showTray);
    }

    if (showTray && els.dsConceptFrame) {
      clearNode(els.dsConceptFrame);
      if (isGenerating) {
        const skel = el("div", "ds-concept-skeleton");
        skel.setAttribute("aria-busy", "true");
        skel.appendChild(el("span", "ds-concept-skeleton-label", "Rendering concept…"));
        els.dsConceptFrame.appendChild(skel);
      } else if (latestRef) {
        const thumbBtn = el("button", "ds-concept-thumb-btn");
        thumbBtn.type = "button";
        thumbBtn.setAttribute("aria-label", `Inspect ${latestRef.filename} in lightbox`);
        setCustomTooltip(thumbBtn, "Click to zoom in lightbox");
        const img = el("img", "ds-concept-preview-img");
        img.src = _resolveDesignRefUrl(ds.project, latestRef);
        img.alt = latestRef.filename;
        thumbBtn.appendChild(img);
        thumbBtn.addEventListener("click", () => _openDesignConceptLightboxForRef(latestRef, thumbBtn));
        els.dsConceptFrame.appendChild(thumbBtn);
      }
    }

    if (els.dsConceptStatusChip) {
      els.dsConceptStatusChip.classList.toggle("hidden", isGenerating || !latestRef);
      els.dsConceptStatusChip.textContent = "Saved to .design/refs/";
    }
    if (els.dsConceptTimer) {
      els.dsConceptTimer.classList.toggle("hidden", !isGenerating);
      if (isGenerating) {
        _syncConceptElapsedLabel();
      } else {
        els.dsConceptTimer.textContent = "";
      }
    }
    if (els.dsConceptSummary) {
      els.dsConceptSummary.textContent = isGenerating
        ? "Nano Banana is composing a custom visual direction mockup from your selections."
        : ds.conceptSummary || "";
    }
    if (els.dsConceptFilename) {
      els.dsConceptFilename.textContent = isGenerating ? "" : latestRef ? latestRef.filename : "";
    }
    if (els.dsConceptZoomBtn) {
      els.dsConceptZoomBtn.classList.toggle("hidden", isGenerating || !latestRef);
      els.dsConceptZoomBtn.disabled = isGenerating || !latestRef;
    }
    if (els.dsConceptRemoveBtn) {
      els.dsConceptRemoveBtn.classList.toggle("hidden", isGenerating || !latestRef);
      els.dsConceptRemoveBtn.disabled = isGenerating || !latestRef;
    }

    _renderConceptRefsStrip(ds);
  }

  async function generateDesignStudioConcept() {
    const ds = state.designStudio;
    if (!ds.project || ds.conceptGenerating) return;

    const reqSeq = ds.requestSeq;
    const targetProject = ds.project;
    const preset = getDesignPresetById(ds.archetype || ds.mood);
    const breakoutFields =
      typeof buildDesignBreakoutPayloadFields === "function"
        ? buildDesignBreakoutPayloadFields(ds)
        : {};
    const paletteHexes =
      ds.proposal && Array.isArray(ds.proposal.palette_hexes) && ds.proposal.palette_hexes.length > 0
        ? ds.proposal.palette_hexes
        : preset.paletteHexes || [];

    ds.conceptGenerating = true;
    ds.conceptError = "";
    ds.conceptStartedAt = Date.now();
    stopDesignStudioConceptTimer(ds);
    if (typeof setInterval === "function") {
      ds.conceptTimerId = setInterval(() => {
        if (!ds.open || !ds.conceptGenerating) {
          stopDesignStudioConceptTimer(ds);
          return;
        }
        _syncConceptElapsedLabel();
      }, 1000);
    }
    renderDesignStudioConceptPanel();

    try {
      const response = await fetch(
        `/api/projects/${encodeURIComponent(targetProject)}/design/generate-concept`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
          },
          body: JSON.stringify({
            mood: preset.title,
            vibe_note: ds.vibeNote || "",
            custom_prompt: (ds.conceptPrompt || "").trim(),
            default_theme: ds.customDefaultTheme || "dark",
            palette_hexes: paletteHexes,
            ...breakoutFields,
          }),
        }
      );
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) return;
      if (!response.ok) {
        let detail = `Concept generation failed (HTTP ${response.status})`;
        try {
          const errJson = await response.json();
          if (errJson && typeof errJson.detail === "string") detail = errJson.detail;
        } catch (_err) {
          // Ignore non-JSON error
        }
        throw new Error(detail);
      }
      const data = await response.json();
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) return;

      stopDesignStudioConceptTimer(ds);
      ds.conceptGenerating = false;
      ds.conceptError = "";
      ds.conceptLatestRef = data && data.ref ? data.ref : null;
      ds.conceptSummary = data && typeof data.summary === "string" ? data.summary : "";
      if (data && Array.isArray(data.refs)) {
        ds.refs = data.refs;
      } else if (ds.conceptLatestRef) {
        ds.refs = [ds.conceptLatestRef, ...ds.refs.filter((r) => r && r.filename !== ds.conceptLatestRef.filename)];
      }
      ds.dirty = true;
      if (ds.messages.length === 0 && !ds.brandEditedManually) {
        ensureDesignProposalSeeded(true);
      }
      renderDesignStudioConceptPanel();
      renderDesignStudioInspiration();
      renderDesignStudioHeader();
    } catch (err) {
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) return;
      stopDesignStudioConceptTimer(ds);
      ds.conceptGenerating = false;
      const msg =
        err instanceof Error ? err.message : "Visual concept generation failed. Try again.";
      ds.conceptError = msg;
      setDesignStudioAlert(msg, "danger");
      renderDesignStudioConceptPanel();
    }
  }

  function bindDesignStudioConceptEvents() {
    if (els.dsConceptPromptInput) {
      els.dsConceptPromptInput.addEventListener("input", () => {
        state.designStudio.conceptPrompt = els.dsConceptPromptInput.value || "";
      });
      els.dsConceptPromptInput.addEventListener("keydown", (event) => {
        if (event && event.key === "Enter" && !state.designStudio.conceptGenerating) {
          if (typeof event.preventDefault === "function") event.preventDefault();
          void generateDesignStudioConcept();
        }
      });
    }
    if (els.dsConceptGenerateBtn) {
      els.dsConceptGenerateBtn.addEventListener("click", () => {
        void generateDesignStudioConcept();
      });
    }
    if (els.dsConceptZoomBtn) {
      els.dsConceptZoomBtn.addEventListener("click", () => {
        if (state.designStudio.conceptLatestRef) {
          _openDesignConceptLightboxForRef(
            state.designStudio.conceptLatestRef,
            els.dsConceptZoomBtn
          );
        }
      });
    }
    if (els.dsConceptRemoveBtn) {
      els.dsConceptRemoveBtn.addEventListener("click", () => {
        if (state.designStudio.conceptLatestRef && state.designStudio.conceptLatestRef.filename) {
          void deleteDesignStudioRef(state.designStudio.conceptLatestRef.filename);
        }
      });
    }
  }
