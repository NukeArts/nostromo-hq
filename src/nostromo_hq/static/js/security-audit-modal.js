  function renderSecAuditMarkdown(container, mdText, fallbackText) {
    if (!container) return;
    container.className = "md-prose";
    container.textContent = "";
    container.appendChild(renderMarkdownToFragment(mdText || "", fallbackText || "Empty content."));
  }

  const _secAuditController = createAuditModalController({
    prefix: "sec",
    apiSlug: "security-audit",
    reportFilename: "SECURITY_AUDIT.md",
    runningChipLabel: "Auditing…",
    runBtnLabel: "Run Security Audit",
    runBtnRunningLabel: "Auditing…",
    viewBtnLabel: "Open Report",
    cleanChipLabel: null,
    startFailFallback: "Unable to start audit",
    loadingReportCopy: "Loading security audit report…",
    emptyReportCopy: "Security audit report is empty.",
    reportLoadFailCopy: "Unable to load audit report",
    loadReportErrCopy: "Failed to load security audit report.",
    fixStartCopy: "Creating remediation ticket(s) and starting Crew…",
    fixTicketOnlyCopy: "Creating remediation ticket(s) in nostromo-tickets…",
    fixFailFallback: "Failed to create fix ticket",
    fixNetworkErr: "Network error while dispatching fix.",
    emptyFixBtnLabel: "Fix All",
    createTicketTooltip: "Create a bugfix ticket for this finding in nostromo-tickets",
    startCrewTooltip(key) {
      return `Bump ${key} and launch a Crew to fix it`;
    },
    fixNowTooltip: "Create ticket, bump to #1, and launch a Crew to fix this finding",
    fixNowBtnClass: "btn-secondary",
    detailsSummaryLabel: "Root Cause, Impact & Remediation Code",
    extraStartBody: () => (typeof secCrossCheck !== "undefined" ? secCrossCheck.startBody() : {}),
    onStatus: (data) => {
      if (typeof secCrossCheck !== "undefined") secCrossCheck.syncStatus(data);
    },
    dom: {
      chip: "projectModalSecChip",
      runBtn: "projectModalSecRunBtn",
      viewBtn: "projectModalSecViewBtn",
      ticketsToggle: "projectModalSecTicketsToggle",
      backdrop: "secAuditBackdrop",
      modal: "secAuditModal",
      closeBtn: "secAuditClose",
      projectBadge: "secAuditProjectBadge",
      updatedMeta: "secAuditUpdatedMeta",
      viewSwitch: "secAuditViewSwitch",
      fontBtn: "secAuditFontBtn",
      severityFilters: "secAuditSeverityFilters",
      scopeSwitch: "secAuditScopeSwitch",
      ticketsBtn: "secAuditTicketsHighBtn",
      fixBtn: "secAuditFixHighBtn",
      feedback: "secAuditFeedback",
      body: "secAuditBody",
    },
    loadLoop(projectName) {
      if (typeof loadProjectSecurityAuditLoop === "function") {
        loadProjectSecurityAuditLoop(projectName);
      }
    },
    teardownLoop() {
      if (typeof teardownSecurityAuditLoopIfClosed === "function") {
        teardownSecurityAuditLoopIfClosed();
      }
    },
    renderMarkdown(container, mdText, fallbackText) {
      if (typeof renderSecAuditMarkdown === "function") {
        renderSecAuditMarkdown(container, mdText, fallbackText);
      }
    },
  });

  const secAuditUi = _secAuditController.ui;

  function stopProjectSecurityAuditPoll() {
    _secAuditController.stopStatusPoll();
  }

  function applySecurityAuditStatus(data) {
    _secAuditController.applyStatus(data);
  }

  function refreshProjectSecurityAudit(projectName, opts) {
    return _secAuditController.refreshStatus(projectName, opts);
  }

  function triggerProjectSecurityAudit() {
    return _secAuditController.triggerAudit();
  }

  function setSecAuditFeedback(message, variant, ticketKeys) {
    _secAuditController.setFeedback(message, variant, ticketKeys);
  }

  function applySecAuditFontSize() {
    _secAuditController.applyFontSize();
  }

  function syncSecAuditViewButtons() {
    _secAuditController.syncViewButtons();
  }

  function dispatchSecurityAuditFix(opts) {
    return _secAuditController.dispatchFix(opts);
  }

  function renderSecurityAuditModalBody() {
    _secAuditController.renderModalBody();
  }

  function fetchSecurityAuditReportData(projectName) {
    return _secAuditController.fetchReportData(projectName);
  }

  function openProjectSecurityAuditReport(projectOverride = null, triggerEl = null) {
    return _secAuditController.openReport(projectOverride, triggerEl);
  }

  function closeSecurityAuditModal(opts) {
    _secAuditController.closeModal(opts);
  }

  function bindSecurityAuditEvents() {
    if (typeof secCrossCheck !== "undefined") secCrossCheck.bind();
    _secAuditController.bindEvents();
  }
