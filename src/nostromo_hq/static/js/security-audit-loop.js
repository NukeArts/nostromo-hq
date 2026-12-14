  const _secLoopController = createAuditLoopController({
    prefix: "sec",
    apiSlug: "security-audit",
    startEndpointSuffix: "/loop",
    startLabel: "Start Harden Loop",
    startTooltip:
      "Run autonomous Audit → Fix → Re-Audit rounds until matching findings reach zero",
    stopTooltip: "Stop the active hardening loop cleanly after the current check",
    loopNoun: "harden loop",
    apiLabel: "Harden Loop API",
    auditSurfaceIdleBtnClass: "btn-secondary",
    getContainers() {
      const nodes = [];
      if (els.projectModalSecLoopStrip) {
        nodes.push(els.projectModalSecLoopStrip);
      }
      if (els.secAuditLoopStrip) {
        nodes.push(els.secAuditLoopStrip);
      }
      return nodes;
    },
    getAuditUi() {
      return typeof secAuditUi !== "undefined" ? secAuditUi : null;
    },
    closeAuditModal(opts) {
      if (typeof closeSecurityAuditModal === "function") {
        closeSecurityAuditModal(opts);
      }
    },
    fetchAuditReportData(projectName) {
      return typeof fetchSecurityAuditReportData === "function"
        ? fetchSecurityAuditReportData(projectName)
        : Promise.resolve(null);
    },
    renderAuditModalBody() {
      if (typeof renderSecurityAuditModalBody === "function") {
        renderSecurityAuditModalBody();
      }
    },
    refreshProjectAudit(projectName, opts) {
      if (typeof refreshProjectSecurityAudit === "function") {
        return refreshProjectSecurityAudit(projectName, opts);
      }
      return Promise.resolve();
    },
  });

  const secLoopUi = _secLoopController.ui;

  function getSecLoopContainers() {
    return _secLoopController.getContainers();
  }

  function isAnySecLoopSurfaceOpenFor(projectName) {
    return _secLoopController.isAnySurfaceOpenFor(projectName);
  }

  function stopSecurityAuditLoopPoll() {
    _secLoopController.stopPoll();
  }

  function teardownSecurityAuditLoopIfClosed() {
    _secLoopController.teardownIfClosed();
  }

  function formatSecLoopPhaseBadge(data) {
    return _secLoopController.formatPhaseBadge(data);
  }

  function formatSecLoopTrend(history) {
    return _secLoopController.formatTrend(history);
  }

  function renderSecLoopContainer(container) {
    _secLoopController.renderContainer(container);
  }

  function renderSecurityAuditLoopStrips() {
    _secLoopController.renderStrips();
  }

  function syncSecurityAuditLoopPoll(projectName) {
    _secLoopController.syncPoll(projectName);
  }

  function applySecurityAuditLoopData(projectName, data, opts) {
    _secLoopController.applyData(projectName, data, opts);
  }

  function fetchSecurityAuditLoopStatus(projectName, opts) {
    return _secLoopController.fetchStatus(projectName, opts);
  }

  function loadProjectSecurityAuditLoop(projectName) {
    _secLoopController.loadLoop(projectName);
  }

  function toggleSecurityAuditLoop(surfaceHint = null) {
    return _secLoopController.toggleLoop(surfaceHint);
  }

  function bindSecurityAuditLoopEvents() {
    _secLoopController.bindEvents();
  }
