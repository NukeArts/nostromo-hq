  function renderProjectModalDocs(overview, activeDoc = "readme") {
    if (!els.projectModalDocsSection || !els.projectModalDocsBody) {
      return;
    }
    const readme =
      overview && typeof overview.readme_markdown === "string"
        ? overview.readme_markdown.trim()
        : "";
    const changelog =
      overview && typeof overview.changelog_markdown === "string"
        ? overview.changelog_markdown.trim()
        : "";
    if (!readme && !changelog) {
      els.projectModalDocsSection.classList.add("hidden");
      clearNode(els.projectModalDocsBody);
      return;
    }
    const tab =
      activeDoc === "changelog" && changelog ? "changelog" : readme ? "readme" : "changelog";
    els.projectModalDocsSection.classList.remove("hidden");
    if (els.projectModalTabReadme) {
      els.projectModalTabReadme.classList.toggle("hidden", !readme);
      els.projectModalTabReadme.classList.toggle("is-active", tab === "readme");
      els.projectModalTabReadme.setAttribute("aria-pressed", String(tab === "readme"));
    }
    if (els.projectModalTabChangelog) {
      els.projectModalTabChangelog.classList.toggle("hidden", !changelog);
      els.projectModalTabChangelog.classList.toggle("is-active", tab === "changelog");
      els.projectModalTabChangelog.setAttribute("aria-pressed", String(tab === "changelog"));
    }
    const rawMd = tab === "changelog" ? changelog : readme;
    const md = cleanProjectDocMarkdown(rawMd);
    applyClampToMarkdownElement(els.projectModalDocsBody, null, {
      text: md,
      fallback: "No documentation.",
      maxLines: 99999,
      maxChars: 999999,
    });
    els.projectModalDocsBody.scrollTop = 0;
  }

  function cleanProjectDocMarkdown(markdownText) {
    if (typeof markdownText !== "string" || !markdownText) {
      return "";
    }
    const lines = markdownText.split(/\r?\n/);
    const out = [];
    let inFence = false;
    for (const line of lines) {
      if (/^\s*(?:```|~~~)/.test(line)) {
        inFence = !inFence;
        out.push(line);
        continue;
      }
      if (inFence) {
        out.push(line);
        continue;
      }
      // Strip invisible HTML marker comments (e.g., <!-- AUTO:VERSION -->)
      let cleaned = line.replace(/\s*<!--[\s\S]*?-->\s*/g, (m, offset) =>
        offset === 0 ? "" : " "
      );
      // Render relative repo file links like [VERSION](VERSION) or [CHANGELOG.md](CHANGELOG.md)
      // as clean inline code/labels rather than raw markdown brackets
      cleaned = cleaned.replace(
        /(?<!!)\[([^\]]+)\]\((?!https?:\/\/|mailto:|file:|\/|#)([A-Za-z0-9._/-]+)\)/g,
        (_m, label) => (label.includes("`") ? label : `\`${label}\``)
      );
      if (line.trim().startsWith("<!--") && !cleaned.trim()) {
        continue;
      }
      out.push(cleaned.trimEnd());
    }
    return out.join("\n").trim();
  }

