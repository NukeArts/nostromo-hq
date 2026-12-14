  function formatRefTicketStatus(status) {
    return formatAuditTicketStatus(status);
  }

  function renderRefAuditMarkdown(container, mdText, fallbackText) {
    if (typeof renderSecAuditMarkdown === "function") {
      renderSecAuditMarkdown(container, mdText, fallbackText);
    }
  }

  const _refAuditController = createAuditModalController({
    prefix: "ref",
    apiSlug: "refactor-audit",
    reportFilename: "REFACTOR_AUDIT.md",
    runningChipLabel: "Running…",
    runBtnLabel: "Run Refactor Audit",
    runBtnRunningLabel: "Running…",
    viewBtnLabel: "View Report",
    cleanChipLabel: "Clean",
    startFailFallback: "Unable to start refactor audit",
    loadingReportCopy: "Loading refactor audit report…",
    emptyReportCopy: "Refactor audit report is empty.",
    reportLoadFailCopy: "Unable to load refactor report",
    loadReportErrCopy: "Failed to load refactor audit report.",
    fixStartCopy: "Creating refactoring ticket(s) and starting Crew…",
    fixTicketOnlyCopy: "Creating refactoring ticket(s) in nostromo-tickets…",
    fixFailFallback: "Failed to create refactor ticket",
    fixNetworkErr: "Network error while dispatching refactor fix.",
    emptyFixBtnLabel: null,
    createTicketTooltip: "Create a refactoring task ticket for this finding",
    startCrewTooltip(key) {
      return `Launch a Crew to refactor ${key}`;
    },
    fixNowTooltip: "Create task ticket and launch a Crew to refactor this finding",
    fixNowBtnClass: "btn-secondary",
    detailsSummaryLabel: "Root Cause, Impact & Remediation",
    dom: {
      chip: "projectModalRefChip",
      runBtn: "projectModalRefRunBtn",
      viewBtn: "projectModalRefViewBtn",
      ticketsToggle: "projectModalRefTicketsToggle",
      backdrop: "refAuditBackdrop",
      modal: "refAuditModal",
      closeBtn: "refAuditClose",
      projectBadge: "refAuditProjectBadge",
      updatedMeta: "refAuditUpdatedMeta",
      viewSwitch: "refAuditViewSwitch",
      fontBtn: "refAuditFontBtn",
      severityFilters: "refAuditSeverityFilters",
      scopeSwitch: "refAuditScopeSwitch",
      ticketsBtn: "refAuditTicketsBtn",
      fixBtn: "refAuditFixBtn",
      feedback: "refAuditFeedback",
      body: "refAuditBody",
    },
    loadLoop(projectName) {
      if (typeof loadProjectRefactorAuditLoop === "function") {
        loadProjectRefactorAuditLoop(projectName);
      }
    },
    teardownLoop() {
      if (typeof teardownRefactorAuditLoopIfClosed === "function") {
        teardownRefactorAuditLoopIfClosed();
      }
    },
    renderMarkdown(container, mdText, fallbackText) {
      renderRefAuditMarkdown(container, mdText, fallbackText);
    },
  });

  const refAuditUi = _refAuditController.ui;

  function stopProjectRefactorAuditPoll() {
    _refAuditController.stopStatusPoll();
  }

  function applyRefactorAuditStatus(data) {
    _refAuditController.applyStatus(data);
  }

  function refreshProjectRefactorAudit(projectName, opts) {
    return _refAuditController.refreshStatus(projectName, opts);
  }

  function triggerProjectRefactorAudit() {
    return _refAuditController.triggerAudit();
  }

  function setRefAuditFeedback(message, variant, ticketKeys) {
    _refAuditController.setFeedback(message, variant, ticketKeys);
  }

  function applyRefAuditFontSize() {
    _refAuditController.applyFontSize();
  }

  function syncRefAuditViewButtons() {
    _refAuditController.syncViewButtons();
  }

  function dispatchRefactorAuditFix(opts) {
    return _refAuditController.dispatchFix(opts);
  }

  function renderRefactorAuditModalBody() {
    _refAuditController.renderModalBody();
  }

  function fetchRefactorAuditReportData(projectName) {
    return _refAuditController.fetchReportData(projectName);
  }

  function openProjectRefactorAuditReport(projectOverride = null, triggerEl = null) {
    return _refAuditController.openReport(projectOverride, triggerEl);
  }

  function closeRefactorAuditModal(opts) {
    _refAuditController.closeModal(opts);
  }

  function bindRefactorAuditEvents() {
    _refAuditController.bindEvents();
  }
