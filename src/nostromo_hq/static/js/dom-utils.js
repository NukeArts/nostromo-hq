  function clearNode(node) {
    if (activeTooltipTrigger && activeTooltipTrigger !== node) {
      let cur = activeTooltipTrigger.parentNode || null;
      while (cur) {
        if (cur === node) {
          hideDarkTooltip();
          break;
        }
        cur = cur.parentNode || null;
      }
    }
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
    if (activeTooltipTrigger && activeTooltipTrigger.isConnected === false) {
      hideDarkTooltip();
    }
  }

  function replaceNodeChildren(node, ...items) {
    if (!node) {
      return;
    }
    const hadTooltipInside = (() => {
      if (!activeTooltipTrigger || activeTooltipTrigger === node) {
        return false;
      }
      let cur = activeTooltipTrigger.parentNode || null;
      while (cur) {
        if (cur === node) {
          return true;
        }
        cur = cur.parentNode || null;
      }
      return false;
    })();
    if (typeof node.replaceChildren === "function") {
      node.replaceChildren(...items);
    } else {
      clearNode(node);
      for (const item of items) {
        if (item === null || item === undefined) {
          continue;
        }
        const tag = typeof item.tagName === "string" ? item.tagName.toUpperCase() : "";
        if (
          (item.nodeType === 11 || tag === "FRAGMENT" || tag === "#FRAGMENT" || tag === "#FRAG") &&
          Array.isArray(item.children)
        ) {
          for (const kid of item.children.slice()) {
            node.appendChild(kid);
          }
        } else {
          node.appendChild(item);
        }
      }
    }
    if (
      hadTooltipInside &&
      activeTooltipTrigger &&
      (activeTooltipTrigger.isConnected === false ||
        (typeof node.contains === "function" && !node.contains(activeTooltipTrigger)))
    ) {
      hideDarkTooltip();
    } else if (activeTooltipTrigger && activeTooltipTrigger.isConnected === false) {
      hideDarkTooltip();
    }
  }

  const SCROLL_CONTAINER_SELECTORS =
    ".artifact-preview, #boss-ticket-list, #boss-dialogue-viewport, #boss-dialogue-thread, #boss-dialogue-modal-body, #boss-crew-log-tail, #boss-workflow-graph, .workflow-graph-rail, .containers-viewport, .table-scroll, .table-wrap, .workloads-list";

  function getWindowScrollX() {
    if (typeof window.scrollX === "number" && Number.isFinite(window.scrollX)) {
      return Math.max(0, window.scrollX);
    }
    if (typeof window.pageXOffset === "number" && Number.isFinite(window.pageXOffset)) {
      return Math.max(0, window.pageXOffset);
    }
    return 0;
  }

  function resolveScrollContainerKey(node, index) {
    if (!node) {
      return `idx:${index}`;
    }
    if (node.id) {
      if (
        (node.id === "boss-dialogue-viewport" ||
          node.id === "boss-dialogue-thread" ||
          node.id === "boss-dialogue-modal-body") &&
        typeof node.getAttribute === "function"
      ) {
        const tid = node.getAttribute("data-rendered-ticket-id") || "";
        return `id:${node.id}:${tid}`;
      }
      if (node.id === "boss-crew-log-tail" && typeof node.getAttribute === "function") {
        const tid = node.getAttribute("data-log-ticket-id") || "";
        return `id:${node.id}:${tid}`;
      }
      if (node.id === "boss-workflow-graph" && typeof node.getAttribute === "function") {
        const tid = node.getAttribute("data-rendered-ticket-id") || "";
        return `id:${node.id}:${tid}`;
      }
      return `id:${node.id}`;
    }
    if (node.classList && node.classList.contains("workflow-graph-rail")) {
      const tid =
        typeof node.getAttribute === "function"
          ? node.getAttribute("data-rendered-ticket-id") || ""
          : "";
      return `workflow-rail:${tid}`;
    }
    const cls = typeof node.className === "string" ? node.className : "";
    let scopeId = "";
    if (typeof node.closest === "function") {
      const hostPanel = node.closest("[id]");
      if (hostPanel && hostPanel.id) {
        scopeId = hostPanel.id;
      }
    }
    if (node.classList && node.classList.contains("artifact-preview")) {
      const proj =
        typeof node.getAttribute === "function"
          ? node.getAttribute("data-artifact-project") || ""
          : "";
      const mode =
        typeof node.getAttribute === "function"
          ? node.getAttribute("data-preview-mode") || ""
          : "";
      return `preview:${scopeId}:${proj}:${mode}`;
    }
    return `cls:${scopeId}:${cls.split(/\s+/)[0] || "node"}:${index}`;
  }

  function snapshotScrollPositions(root = document) {
    const windowX = getWindowScrollX();
    const windowY = typeof getWindowScrollY === "function" ? getWindowScrollY() : 0;
    const containers = new Map();
    if (root && typeof root.querySelectorAll === "function") {
      const nodes = Array.from(root.querySelectorAll(SCROLL_CONTAINER_SELECTORS));
      nodes.forEach((node, idx) => {
        if (!node) {
          return;
        }
        const scrollTop =
          typeof node.scrollTop === "number" && Number.isFinite(node.scrollTop)
            ? node.scrollTop
            : 0;
        const scrollLeft =
          typeof node.scrollLeft === "number" && Number.isFinite(node.scrollLeft)
            ? node.scrollLeft
            : 0;
        if (scrollTop > 0 || scrollLeft > 0) {
          const key = resolveScrollContainerKey(node, idx);
          containers.set(key, { node, scrollTop, scrollLeft });
        }
      });
    }
    return { windowX, windowY, containers };
  }

  function restoreScrollPositions(snapshot, root = document) {
    if (!snapshot) {
      return;
    }
    if (
      snapshot.containers &&
      snapshot.containers.size > 0 &&
      root &&
      typeof root.querySelectorAll === "function"
    ) {
      const nodes = Array.from(root.querySelectorAll(SCROLL_CONTAINER_SELECTORS));
      nodes.forEach((node, idx) => {
        if (!node) {
          return;
        }
        if (
          (node.id === "boss-crew-log-tail" ||
            node.id === "boss-dialogue-viewport" ||
            node.id === "boss-dialogue-thread" ||
            node.id === "boss-dialogue-modal-body") &&
          node.dataset &&
          node.dataset.scrollAutoFollowed === "1"
        ) {
          delete node.dataset.scrollAutoFollowed;
          return;
        }
        const key = resolveScrollContainerKey(node, idx);
        const saved = snapshot.containers.get(key);
        if (!saved) {
          return;
        }
        if (saved.scrollTop > 0 && node.scrollTop !== saved.scrollTop) {
          node.scrollTop = saved.scrollTop;
        }
        if (saved.scrollLeft > 0 && node.scrollLeft !== saved.scrollLeft) {
          node.scrollLeft = saved.scrollLeft;
        }
      });
    }
    if (typeof window.scrollTo === "function") {
      const currentX = getWindowScrollX();
      const currentY = typeof getWindowScrollY === "function" ? getWindowScrollY() : 0;
      if (
        Math.abs(currentX - snapshot.windowX) > 0 ||
        Math.abs(currentY - snapshot.windowY) > 0
      ) {
        window.scrollTo(snapshot.windowX, snapshot.windowY);
      }
    }
  }

  function buildArtifactPreviewFingerprint(artifact, mode) {
    if (!artifact) {
      return "empty";
    }
    const normalizedMode = mode === "raw" ? "raw" : "rendered";
    return [
      artifact.project || "",
      normalizedMode,
      artifact.updated_at || "",
      artifact.error || "",
      artifact.truncated ? "1" : "0",
      artifact.relative_path || "",
      artifact.line_count ?? "",
      artifact.size_bytes ?? "",
      artifact.preview || "",
    ].join("\u0000");
  }

  function buildBossDialogueThreadFingerprint(
    detail,
    mode,
    threadExpanded,
    visibleCount,
    shownEntries,
    startIdx
  ) {
    if (!detail) {
      return "none";
    }
    const parts = [
      String(detail.id),
      detail.project || "",
      mode || "chat",
      threadExpanded ? "1" : "0",
      String(visibleCount),
    ];
    for (let i = 0; i < shownEntries.length; i += 1) {
      const entry = shownEntries[i];
      const origIdx = startIdx + i;
      parts.push(
        String(entry.id ?? origIdx),
        String(entry.role || ""),
        String(entry.kind || ""),
        String(entry.artifact_path || ""),
        String(entry.created_at || ""),
        String(entry.content ?? "")
      );
    }
    return parts.join("\u0000");
  }

  function shortHash(value) {
    const str = String(value || "");
    let hash = 2166136261;
    for (let i = 0; i < str.length; i += 1) {
      hash ^= str.charCodeAt(i);
      hash = Math.imul(hash, 16777619);
    }
    return (hash >>> 0).toString(36);
  }

  function setNoteExpanded(key, expanded) {
    if (!key) {
      return;
    }
    if (expanded) {
      if (!state.expandedNotes.has(key) && state.expandedNotes.size >= MAX_EXPANDED_NOTES) {
        const oldestKey = state.expandedNotes.values().next().value;
        if (oldestKey !== undefined) {
          state.expandedNotes.delete(oldestKey);
        }
      }
      state.expandedNotes.add(key);
    } else {
      state.expandedNotes.delete(key);
    }
  }

  function normalizeClampText(rawText) {
    if (rawText === null || rawText === undefined) {
      return "";
    }
    return String(rawText).replace(/\r\n?/g, "\n").trim();
  }

  function shouldClampText(rawText, maxChars, maxLines) {
    const normalized = normalizeClampText(rawText);
    if (!normalized) {
      return false;
    }
    const lineCount = normalized.split("\n").length;
    return normalized.length > maxChars || lineCount > maxLines;
  }

  function buildRunSignature(run) {
    if (!run || typeof run !== "object") {
      return "|||||";
    }
    const crew = typeof run.crew === "string" ? run.crew.trim() : "";
    return `${run.ts || ""}|${run.project || ""}|${run.role || ""}|${crew}|${run.status || ""}|${shortHash(run.notes || "")}`;
  }

  function buildRunNoteKey(scope, run, dupIdx) {
    return `${scope}|${buildRunSignature(run)}#${dupIdx}`;
  }

  function nextDuplicateIndex(seenMap, signature) {
    const count = seenMap.get(signature) || 0;
    seenMap.set(signature, count + 1);
    return count;
  }

  function isSameRun(a, b) {
    if (!a || !b || typeof a !== "object" || typeof b !== "object") {
      return false;
    }
    return (
      (a.ts || "") === (b.ts || "") &&
      (a.project || "") === (b.project || "") &&
      (a.role || "") === (b.role || "") &&
      (a.status || "") === (b.status || "") &&
      String(a.notes || "") === String(b.notes || "")
    );
  }

