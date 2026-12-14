  function renderLocalServices(rawSnapshot) {
    const bodyNode = els.localServicesBody;
    const badgeNode = els.localServicesStatusBadge;
    if (!bodyNode) {
      return;
    }
    const snapshot = rawSnapshot && typeof rawSnapshot === "object" ? rawSnapshot : null;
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
      row.appendChild(right);
      return row;
    });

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

