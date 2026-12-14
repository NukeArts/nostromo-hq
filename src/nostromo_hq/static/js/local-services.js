  const localServicesUi = { busy: {}, confirmName: "", error: "", snapshot: null };

  function localServiceActionLabel(action) {
    return { start: "Starting…", run: "Running…", stop: "Stopping…", restart: "Restarting…" }[
      action
    ];
  }

  function reconcileLocalServicesUi(list) {
    const byName = {};
    list.forEach((svc) => {
      byName[String(svc.name || "")] = svc;
    });
    const confirmSvc = byName[localServicesUi.confirmName];
    if (
      localServicesUi.confirmName &&
      (!confirmSvc || String(confirmSvc.active_state || "").toLowerCase() !== "active")
    ) {
      localServicesUi.confirmName = "";
    }
  }

  async function controlLocalService(svc, action) {
    const name = String(svc.name || "");
    if (!name || localServicesUi.busy[name]) {
      return;
    }
    const isRun = action === "start" && svc.service_type === "oneshot";
    localServicesUi.busy[name] = isRun ? "run" : action;
    localServicesUi.confirmName = "";
    localServicesUi.error = "";
    renderLocalServices(localServicesUi.snapshot);
    try {
      const resp = await fetch(
        `/api/services/${encodeURIComponent(name)}/${encodeURIComponent(action)}`,
        { method: "POST", headers: { Accept: "application/json" }, cache: "no-store" }
      );
      let payload = null;
      try {
        payload = await resp.json();
      } catch (_parseErr) {
        payload = null;
      }
      if (!resp.ok) {
        const detail = payload && typeof payload.detail === "string" ? payload.detail : "";
        localServicesUi.error = detail || `Could not ${action} ${name} (HTTP ${resp.status})`;
      } else if (payload && payload.services) {
        localServicesUi.snapshot = payload.services;
      }
    } catch (_err) {
      localServicesUi.error = `Could not ${action} ${name}: network error`;
    } finally {
      delete localServicesUi.busy[name];
      renderLocalServices(localServicesUi.snapshot);
    }
  }

  function buildLocalServiceButton(label, variant, ariaLabel, onClick, busyLabel) {
    const btn = el("button", `local-service-btn local-service-btn-${variant}`, busyLabel || label);
    btn.type = "button";
    btn.setAttribute("aria-label", ariaLabel);
    btn.addEventListener("click", onClick);
    return btn;
  }

  function buildLocalServiceActions(svc, stateStr) {
    const name = String(svc.name || "");
    const wrap = el("span", "local-service-actions");
    const busyAction = localServicesUi.busy[name];
    const busyLabel = busyAction ? localServiceActionLabel(busyAction) : "";
    const add = (label, variant, ariaLabel, action, tip) => {
      const isBusyBtn = busyAction && (action === busyAction || (busyAction === "run" && action === "start"));
      const btn = buildLocalServiceButton(
        label,
        variant,
        `${ariaLabel} ${name}`,
        () => controlLocalService(svc, action),
        isBusyBtn ? busyLabel : ""
      );
      if (busyAction) {
        btn.disabled = true;
        btn.setAttribute("aria-busy", "true");
      }
      if (tip) {
        setCustomTooltip(btn, tip);
      }
      wrap.appendChild(btn);
    };
    if (stateStr !== "active" && stateStr !== "activating") {
      const isOneshot = svc.service_type === "oneshot";
      add(isOneshot ? "Run" : "Start", "start", isOneshot ? "Run" : "Start", "start");
      return wrap;
    }
    const restartTip =
      name === "nostromo-hq" ? "Restarts this dashboard; the page reconnects shortly" : "";
    add("Restart", "restart", "Restart", "restart", restartTip);
    if (svc.can_stop === false) {
      return wrap;
    }
    if (svc.protected && localServicesUi.confirmName === name && !busyAction) {
      const confirmBtn = buildLocalServiceButton(
        "Confirm Stop",
        "confirm",
        `Confirm stop ${name}`,
        () => controlLocalService(svc, "stop")
      );
      const cancelBtn = buildLocalServiceButton("Cancel", "cancel", `Cancel stop ${name}`, () => {
        localServicesUi.confirmName = "";
        renderLocalServices(localServicesUi.snapshot);
      });
      wrap.appendChild(confirmBtn);
      wrap.appendChild(cancelBtn);
      return wrap;
    }
    if (svc.protected) {
      const stopBtn = buildLocalServiceButton(
        "Stop",
        "stop",
        `Stop ${name}`,
        () => {
          localServicesUi.confirmName = name;
          renderLocalServices(localServicesUi.snapshot);
        },
        busyAction === "stop" ? busyLabel : ""
      );
      if (busyAction) {
        stopBtn.disabled = true;
        stopBtn.setAttribute("aria-busy", "true");
      }
      setCustomTooltip(stopBtn, "Core service: Stop asks for confirmation");
      wrap.appendChild(stopBtn);
      return wrap;
    }
    add("Stop", "stop", "Stop", "stop");
    return wrap;
  }

  function buildLocalServicesErrorBanner() {
    const banner = el("div", "local-services-error-banner");
    banner.setAttribute("role", "alert");
    banner.appendChild(el("span", "local-services-error-text", localServicesUi.error));
    const dismiss = el("button", "local-service-btn local-service-btn-cancel", "Dismiss");
    dismiss.type = "button";
    dismiss.setAttribute("aria-label", "Dismiss service error");
    dismiss.addEventListener("click", () => {
      localServicesUi.error = "";
      renderLocalServices(localServicesUi.snapshot);
    });
    banner.appendChild(dismiss);
    return banner;
  }

  function renderLocalServices(rawSnapshot) {
    const bodyNode = els.localServicesBody;
    const badgeNode = els.localServicesStatusBadge;
    if (!bodyNode) {
      return;
    }
    const snapshot = rawSnapshot && typeof rawSnapshot === "object" ? rawSnapshot : null;
    localServicesUi.snapshot = snapshot;
    if (!snapshot || snapshot.available === false) {
      if (badgeNode) {
        setBadge(badgeNode, "Unavailable", "warn");
      }
      replaceNodeChildren(
        bodyNode,
        el(
          "div",
          "containers-strip containers-strip-idle",
          (snapshot && snapshot.error) || "Local systemd service status unavailable"
        )
      );
      return;
    }

    const list = Array.isArray(snapshot.services) ? snapshot.services : [];
    const running = Number(snapshot.running_count || 0);
    if (badgeNode) {
      if (list.length === 0) {
        setBadge(badgeNode, "None", "neutral");
      } else if (running === list.length) {
        setBadge(badgeNode, `${running} Running`, "ok");
      } else {
        setBadge(badgeNode, `${running} / ${list.length} Running`, running > 0 ? "info" : "neutral");
      }
    }

    if (list.length === 0) {
      replaceNodeChildren(
        bodyNode,
        el("div", "containers-strip containers-strip-idle", "No local systemd user services installed")
      );
      return;
    }

    reconcileLocalServicesUi(list);
    const loc = typeof window !== "undefined" && window.location ? window.location : null;
    const proto = loc && loc.protocol === "https:" ? "https:" : "http:";
    const host = (loc && loc.hostname) || "localhost";

    const rows = list.map((svc) => {
      const row = el("div", "local-service-row");
      const left = el("div", "local-service-left");
      const stateStr = String(svc.active_state || "unknown").toLowerCase();
      const badgeVariant =
        stateStr === "active"
          ? "ok"
          : stateStr === "failed"
            ? "danger"
            : stateStr === "activating"
              ? "warn"
              : "neutral";
      const stateLabel =
        stateStr === "active"
          ? "Running"
          : stateStr.charAt(0).toUpperCase() + stateStr.slice(1);
      left.appendChild(el("span", `badge badge-${badgeVariant}`, stateLabel));
      left.appendChild(el("span", "local-service-name mono", svc.name || svc.unit || "service"));
      if (svc.description) {
        left.appendChild(el("span", "local-service-desc", svc.description));
      }
      row.appendChild(left);

      const right = el("div", "local-service-right mono");
      if (typeof svc.memory_mib === "number" && Number.isFinite(svc.memory_mib)) {
        right.appendChild(el("span", "", formatRssMib(svc.memory_mib)));
      }
      if (typeof svc.pid === "number" && svc.pid > 0) {
        right.appendChild(el("span", "", `PID ${svc.pid}`));
      }
      if (typeof svc.port === "number" && svc.port > 0 && stateStr === "active") {
        const openBtn = el("button", "local-service-open-link", `Open :${svc.port} ↗`);
        openBtn.type = "button";
        const targetUrl = `${proto}//${host}:${svc.port}/`;
        openBtn.addEventListener("click", () => {
          window.open(targetUrl, "_blank", "noopener,noreferrer");
        });
        setCustomTooltip(openBtn, `Open ${svc.name} on ${host}:${svc.port}`);
        right.appendChild(openBtn);
      }
      right.appendChild(buildLocalServiceActions(svc, stateStr));
      row.appendChild(right);
      return row;
    });

    if (localServicesUi.error) {
      rows.unshift(buildLocalServicesErrorBanner());
    }
    replaceNodeChildren(bodyNode, ...rows);
  }

  async function fetchLocalServices() {
    if (!els.localServicesBody) {
      return;
    }
    try {
      const resp = await fetch("/api/services", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!resp.ok) {
        renderLocalServices({ available: false, error: `Services check returned HTTP ${resp.status}` });
        return;
      }
      const data = await resp.json();
      renderLocalServices(data);
    } catch (_err) {
      renderLocalServices({ available: false, error: "Could not reach /api/services" });
    }
  }

