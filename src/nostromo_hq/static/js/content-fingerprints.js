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

