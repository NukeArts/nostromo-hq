  function truncateContainerTooltip(text, maxChars = CONTAINER_TOOLTIP_MAX_CHARS) {
    const cleaned = String(text === null || text === undefined ? "" : text)
      .replace(/\s+/g, " ")
      .trim();
    if (!cleaned) {
      return "";
    }
    if (cleaned.length <= maxChars) {
      return cleaned;
    }
    return `${cleaned.slice(0, Math.max(1, maxChars - 1)).trimEnd()}…`;
  }

  function containerStateMeta(rawState) {
    const normalized = String(rawState === null || rawState === undefined ? "" : rawState)
      .trim()
      .toLowerCase();
    if (normalized === "running") {
      return { label: "Running", variant: "ok" };
    }
    if (normalized === "paused") {
      return { label: "Paused", variant: "warn" };
    }
    if (normalized === "restarting") {
      return { label: "Restarting", variant: "warn" };
    }
    if (normalized === "dead") {
      return { label: "Dead", variant: "danger" };
    }
    if (normalized === "exited" || normalized === "stopped") {
      return { label: "Exited", variant: "neutral" };
    }
    if (normalized === "created" || normalized === "configured") {
      return { label: "Created", variant: "neutral" };
    }
    if (!normalized) {
      return { label: "Unknown", variant: "neutral" };
    }
    const readable = normalized
      .replace(/[_-]+/g, " ")
      .replace(/\b[a-z]/g, (ch) => ch.toUpperCase());
    return { label: readable, variant: "neutral" };
  }

  function normalizeContainersSnapshot(raw) {
    if (!raw || typeof raw !== "object") {
      return {
        available: false,
        error: "Rootless Podman status unavailable",
        running_count: 0,
        total_count: 0,
        containers: [],
      };
    }

    const available = Boolean(raw.available);
    const error = raw.error ? String(raw.error).trim() : null;
    const rawList = Array.isArray(raw.containers) ? raw.containers : [];
    const normalizedList = [];

    for (const item of rawList) {
      if (!item || typeof item !== "object" || Array.isArray(item)) {
        continue;
      }
      const id = String(item.id || "").trim();
      const name = String(item.name || "").trim() || (id ? id.slice(0, 12) : "unnamed");
      const image = String(item.image || "").trim();
      const state = String(item.state || "").trim().toLowerCase();
      const statusText = String(item.status_text || "").trim();
      const createdAt = String(item.created_at || "").trim();
      const ports = Array.isArray(item.ports)
        ? item.ports.map((p) => String(p === null || p === undefined ? "" : p).trim()).filter(Boolean)
        : [];
      normalizedList.push({
        id,
        name,
        image,
        state,
        status_text: statusText,
        ports,
        created_at: createdAt,
      });
    }

    normalizedList.sort((a, b) => {
      const aRun = a.state === "running" ? 0 : 1;
      const bRun = b.state === "running" ? 0 : 1;
      if (aRun !== bRun) {
        return aRun - bRun;
      }
      const nameCmp = a.name.toLowerCase().localeCompare(b.name.toLowerCase());
      if (nameCmp !== 0) {
        return nameCmp;
      }
      return a.id.localeCompare(b.id);
    });

    const containers = available ? normalizedList : [];
    const totalCount = containers.length;
    const runningCount = containers.filter((c) => c.state === "running").length;

    return {
      available,
      error,
      running_count: runningCount,
      total_count: totalCount,
      containers,
    };
  }

  function applyCompactContainerTooltip(node, rawText) {
    const tipText = truncateContainerTooltip(rawText, CONTAINER_TOOLTIP_MAX_CHARS);
    if (!tipText) {
      return;
    }
    node.setAttribute("tabindex", "0");
    node.setAttribute("data-tooltip-compact", "true");
    setCustomTooltip(node, tipText);
  }

  function createContainerRow(container) {
    const row = el("div", "container-row");
    row.setAttribute("role", "listitem");

    const nameCell = el("span", "container-cell container-name mono", container.name);
    const shortId = container.id ? container.id.slice(0, 12) : "";
    const nameTip =
      shortId && shortId !== container.name
        ? `${container.name} (${shortId})`
        : container.name;
    applyCompactContainerTooltip(nameCell, nameTip);
    row.appendChild(nameCell);

    const stateMeta = containerStateMeta(container.state);
    const stateCell = el("span", "container-cell container-state-cell");
    stateCell.appendChild(
      el("span", `badge badge-${stateMeta.variant} container-state-pill`, stateMeta.label)
    );
    row.appendChild(stateCell);

    const metaGroup = el("div", "container-meta-group");

    const imageDisplay = container.image || "—";
    const imageCell = el(
      "span",
      `container-cell container-image mono${imageDisplay === "—" ? " container-placeholder" : ""}`,
      imageDisplay
    );
    if (container.image) {
      applyCompactContainerTooltip(imageCell, container.image);
    }
    metaGroup.appendChild(imageCell);

    const portsCell = el("span", "container-cell container-ports mono");
    if (container.ports.length === 0) {
      portsCell.appendChild(el("span", "container-placeholder", "—"));
    } else {
      const visiblePorts = container.ports.slice(0, CONTAINER_VISIBLE_PORTS_LIMIT).join(", ");
      portsCell.appendChild(el("span", "container-ports-text", visiblePorts));
      if (container.ports.length > CONTAINER_VISIBLE_PORTS_LIMIT) {
        portsCell.appendChild(
          el("span", "container-ports-more", `+${container.ports.length - CONTAINER_VISIBLE_PORTS_LIMIT}`)
        );
      }
      applyCompactContainerTooltip(portsCell, container.ports.join(", "));
    }
    metaGroup.appendChild(portsCell);

    const statusDisplay = container.status_text || "—";
    const statusCell = el(
      "span",
      `container-cell container-status mono${statusDisplay === "—" ? " container-placeholder" : ""}`,
      statusDisplay
    );
    if (container.status_text) {
      const statusTip = container.created_at
        ? `${container.status_text} · Created ${container.created_at}`
        : container.status_text;
      applyCompactContainerTooltip(statusCell, statusTip);
    }
    metaGroup.appendChild(statusCell);

    row.appendChild(metaGroup);
    return row;
  }

  function renderContainers(rawSnapshot) {
    const snapshot = normalizeContainersSnapshot(rawSnapshot);
    state.latestContainers = snapshot;

    const badgeNode = els.containersStatusBadge;
    const panelNode = els.containersPanel;
    const bodyNode = els.containersBody;

    if (badgeNode) {
      if (!snapshot.available) {
        setBadge(badgeNode, "Unavailable", "warn");
      } else if (snapshot.total_count === 0) {
        setBadge(badgeNode, "Idle", "neutral");
      } else {
        const variant = snapshot.running_count > 0 ? "ok" : "neutral";
        setBadge(
          badgeNode,
          `${snapshot.running_count} running / ${snapshot.total_count} total`,
          variant
        );
      }
    }

    const isCompact = !snapshot.available || snapshot.containers.length === 0;
    if (panelNode) {
      panelNode.classList.toggle("is-compact", isCompact);
    }

    if (!bodyNode) {
      return;
    }

    const signature = JSON.stringify(snapshot);
    if (state.latestContainersSignature === signature) {
      return;
    }

    const prevWindowScrollY =
      typeof window.scrollY === "number" && Number.isFinite(window.scrollY)
        ? Math.max(0, window.scrollY)
        : 0;
    const existingViewport =
      typeof bodyNode.querySelector === "function"
        ? bodyNode.querySelector(".containers-viewport")
        : null;
    const prevListScrollTop =
      existingViewport &&
        typeof existingViewport.scrollTop === "number" &&
        Number.isFinite(existingViewport.scrollTop)
        ? Math.max(0, existingViewport.scrollTop)
        : 0;

    state.latestContainersSignature = signature;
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

    if (!snapshot.available) {
      const errorText = snapshot.error || "Rootless Podman is unavailable";
      const strip = el("div", "containers-strip containers-strip-warn");
      strip.setAttribute("role", "status");
      strip.appendChild(el("span", "containers-strip-text mono", errorText));
      applyCompactContainerTooltip(strip, errorText);
      swapChildren(bodyNode, strip);
      syncOverviewInspect("containers", [], { disabled: true });
    } else if (snapshot.containers.length === 0) {
      const strip = el("div", "containers-strip containers-strip-idle");
      strip.appendChild(el("span", "containers-strip-text", "No rootless Podman containers running"));
      swapChildren(bodyNode, strip);
      syncOverviewInspect("containers", []);
    } else {
      const viewport = el("div", "containers-viewport");
      viewport.setAttribute("role", "region");
      viewport.setAttribute("aria-label", "Rootless Podman containers");

      const head = el("div", "containers-list-head");
      head.setAttribute("aria-hidden", "true");
      head.appendChild(el("span", "", "Container"));
      head.appendChild(el("span", "", "State"));
      head.appendChild(el("span", "", "Image"));
      head.appendChild(el("span", "", "Ports"));
      head.appendChild(el("span", "", "Status"));
      viewport.appendChild(head);

      const rows = el("div", "containers-rows");
      rows.setAttribute("role", "list");
      const rankedContainers = overviewInspectOrderRunningFirst(
        snapshot.containers,
        (container) => String(container.state || "").toLowerCase() === "running"
      );
      for (const container of rankedContainers.slice(0, OVERVIEW_INSPECT_INLINE_LIMIT)) {
        rows.appendChild(createContainerRow(container));
      }
      viewport.appendChild(rows);
      swapChildren(bodyNode, viewport, createOverviewInspectFooter(rankedContainers.length));
      syncOverviewInspect(
        "containers",
        rankedContainers.map((container) => ({
          search: [container.name, container.id, container.image, container.state, ...container.ports]
            .filter(Boolean)
            .join(" "),
          build: () => createContainerRow(container),
        }))
      );

      if (prevListScrollTop > 0) {
        viewport.scrollTop = prevListScrollTop;
      }
    }

    if (prevWindowScrollY > 0 && typeof window.scrollTo === "function") {
      const currentY =
        typeof window.scrollY === "number" && Number.isFinite(window.scrollY)
          ? Math.max(0, window.scrollY)
          : 0;
      if (Math.abs(currentY - prevWindowScrollY) > 1) {
        window.scrollTo(0, prevWindowScrollY);
      }
    }
  }
