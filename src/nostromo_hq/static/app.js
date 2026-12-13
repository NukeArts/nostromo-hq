(() => {
  "use strict";

  const AGENT_ROLES = ["boss", "ui-designer", "dev", "qa", "ui-grader"];
  const VALID_TABS = new Set(["overview", ...AGENT_ROLES]);
  const DEFAULT_OVERVIEW_TELEMETRY_LIMIT = 8;
  const DEFAULT_AGENT_RUNS_LIMIT = 5;
  const WORKLOAD_RETENTION_MS = 60 * 1000;
  const WORKLOAD_RING_BUFFER_MAX = 20;
  const WORKLOAD_TOOLTIP_MAX_CHARS = 160;
  const DEFAULT_BOSS_TICKETS_LIMIT = 8;
  const DEFAULT_BOSS_DIALOGUE_LIMIT = 5;
  const BOSS_DIALOGUE_AUTO_FOLLOW_THRESHOLD_PX = 48;
  const BOSS_DIALOGUE_JUMP_LATEST_THRESHOLD_PX = 80;
  const BOSS_REOPEN_NOTICE_TTL_MS = 4500;
  const REOPENABLE_TICKET_STATUSES = new Set(["blocked", "done"]);
  const CANONICAL_TICKET_STATUSES = ["open", "in_progress", "in_review", "blocked", "done"];
  const MAX_EXPANDED_NOTES = 200;
  const NOTE_CLAMP_1_CHARS = 110;
  const NOTE_CLAMP_1_LINES = 1;
  const NOTE_CLAMP_2_CHARS = 140;
  const NOTE_CLAMP_2_LINES = 2;
  const DESC_CLAMP_3_CHARS = 220;
  const DESC_CLAMP_3_LINES = 3;
  const MSG_CLAMP_4_CHARS = 280;
  const MSG_CLAMP_4_LINES = 4;
  const MAX_CPU_SPARKLINE_POINTS = 24;
  const CPU_SPARKLINE_WIDTH = 120;
  const CPU_SPARKLINE_HEIGHT = 28;
  const CPU_SPARKLINE_TOP_PAD = 4;
  const CPU_SPARKLINE_BOTTOM_Y = 25;
  const SVG_NS = "http" + "://www.w3.org/2000/svg";
  const TELEMETRY_WINDOW_24H_MS = 24 * 60 * 60 * 1000;
  const TELEMETRY_FUTURE_SKEW_MS = 5 * 60 * 1000;
  const TELEMETRY_TICKET_KEY_RE = /\bTKT-\d+\b/i;
  const UI_MAX_DIRTY_FILES = 15;
  const TOOLTIP_MAX_DIRTY_FILES = 5;
  const CONTAINER_TOOLTIP_MAX_CHARS = 160;
  const CONTAINER_VISIBLE_PORTS_LIMIT = 2;

  let clampDomSeq = 0;

  const state = {
    refreshTimerId: null,
    agentElapsedTimerId: null,
    workloadAgeTimerId: null,
    workloadBufferSeq: 0,
    isRefreshing: false,
    intervalSeconds: 15,
    lastActiveIntervalSeconds: 15,
    autoRefreshEnabled: true,
    activeTab: "overview",
    selectedArtifactProject: {},
    artifactPreviewMode: {},
    agentActiveView: Object.create(null),
    latestAgentByRole: Object.create(null),
    latestTelemetry: null,
    latestDashboardGeneratedAt: null,
    latestWorkspaces: null,
    latestWorkloads: null,
    latestContainers: null,
    latestContainersSignature: null,
    latestAgents: null,
    latestTickets: null,
    latestCrew: null,
    latestAutopilot: null,
    autopilotBusy: false,
    autopilotBusyAction: null,
    autopilotPendingEnabled: null,
    autopilotError: null,
    autopilotTriggeredFeedback: false,
    autopilotTriggeredTimerId: null,
    autopilotMutationSeq: 0,
    cpuLoadHistory: [],
    expandedNotes: new Set(),
    overviewTelemetryExpanded: false,
    agentRunsExpanded: Object.create(null),
    workloadsExpanded: Object.create(null),
    workloadBuffers: Object.create(null),
    workloadFrozen: Object.create(null),
    workloadFrozenSnapshot: Object.create(null),
    workloadScrollTop: Object.create(null),
    workloadLatestAgentPayloads: Object.create(null),
    workspaceBoardExpanded: Object.create(null),
    workspaceDirtyExpanded: Object.create(null),
    artifactScreenshotsExpanded: Object.create(null),
    bossTicketsExpanded: false,
    bossAgentCoreExpanded: false,
    bossCrewLogExpanded: Object.create(null),
    bossThreadExpanded: Object.create(null),
    bossSpotlightHighlightTimerId: null,
    bossSpotlightHighlightKey: null,
    bossSpotlightHighlightTicketId: null,
    bossCrewNotices: Object.create(null),
    bossCrewNoticeTimers: Object.create(null),
    bossReopeningTicketIds: new Set(),
    bossBumpingTicketIds: new Set(),
    workloadsViewMode: "resources",
    crewElapsedTimerId: null,
    metricsHistoryWindow: "1h",
    metricsReportWindow: "24h",
    metricsHistory: null,
    latestMetrics: null,
    powerProfile: null,
    bossReopenedSuppressedRuns: Object.create(null),
    bossLaunchingTicketIds: new Set(),
    bossCrewLaunchSeq: 0,
    bossDismissedFrictionRuns: Object.create(null),
    bossRerunDoneConfirmTicketId: null,
    bossWorkflowActiveDetail: undefined,
    bossTicketRequestSeq: 0,
    bossTicketsOverviewSeq: 0,
    bossComposerMode: "write",
    bossTicketStatusFilter: "",
    bossTicketProjectFilter: "",
    selectedBossTicketId: null,
    selectedBossTicketDetail: null,
    pendingDeepLinkTicketKey: null,
    bossDialogueMode: "chat",
    bossDialoguePendingScrollBehavior: null,
    bossDialogueNeedsAnchorOnTabShow: false,
    bossDialogueModalOpen: false,
    bossDialogueModalTicketId: null,
    bossDialogueModalTriggerEl: null,
    bossDialogueModalHistoryPushed: false,
    bossDialogueModalIgnoringPopstate: false,
    bossMobileView: "list",
    bossMobileListScrollY: 0,
    bossDetailFetchError: null,
    projectModalOpen: false,
    projectModalProject: null,
    projectModalData: null,
    projectModalLoading: false,
    projectModalError: null,
    projectModalRequestSeq: 0,
    projectModalTriggerEl: null,
    metricsReportModalOpen: false,
    metricsReportTriggerEl: null,
    metricsReportHistoryPushed: false,
    archivedProjectsModalOpen: false,
    archivedProjectsTriggerEl: null,
    archivedProjectsHistoryPushed: false,
    uberAgent: {
      open: false,
      stateData: null,
      completedSignature: "",
      lastLiveSignature: "",
      lastLiveStepsSignature: "",
      lastLivePartial: null,
      pollTimerId: null,
      elapsedTimerId: null,
      pendingAttachments: [],
      uploadingCount: 0,
      sending: false,
      stopping: false,
      contextEnabled: true,
      resetConfirmOpen: false,
      expandedStepIds: new Set(),
      liveStepsExpanded: false,
      error: null,
      historyPushed: false,
      ignoringPopstate: false,
      openedHash: "",
      openedTab: "overview",
      navigatedWhileOpen: false,
      savedScrollY: 0,
      pinnedToBottom: true,
      triggerEl: null,
      lightboxOpen: false,
      lightboxTriggerEl: null,
      fetchInFlight: false,
    },
    timeline: {
      rangeHours: 24,
      zoom: 1,
      pinnedToLive: true,
      savedScrollLeft: 0,
      needsRender: false,
      lastRenderedClientWidth: 0,
      data: null,
      fetchSeq: 0,
      isDragging: false,
      dragStartX: 0,
      dragStartScrollLeft: 0,
      dragMoved: false,
      programmaticScroll: false,
    },
    filters: {
      project: "",
      role: "",
      crew: "",
      status: "",
    },
    theme: "dark",
    textSize: "normal",
    projectModalHistoryPushed: false,
    bossMobileDetailHistoryPushed: false,
    ignoringOverlayPopstate: false,
    uiDesignerStudioProject: "",
    designStudio: {
      open: false,
      project: null,
      loading: false,
      saving: false,
      chatting: false,
      uploading: false,
      requestSeq: 0,
      historyPushed: false,
      triggerEl: null,
      dirty: false,
      modeChoice: "pragmatic-dark", // "pragmatic-dark" | "pragmatic-light" | "custom"
      step: 1, // 1..4
      mood: "dark-studio",
      vibeNote: "",
      customDefaultTheme: "dark",
      exampleUrls: [],
      refs: [],
      messages: [],
      proposal: null,
      brandMarkdown: "",
      brandEditedManually: false,
      brandViewMode: "preview", // "preview" | "edit"
      step3MobilePane: "chat", // "chat" | "brief"
      createRestyleTicket: false,
      alertText: "",
      alertVariant: "danger",
    },
    boardLightbox: {
      open: false,
      project: "",
      items: [],
      index: 0,
      triggerEl: null,
      historyPushed: false,
    },
  };

  const els = {
    overallHealthBadge: document.getElementById("overall-health-badge"),
    lastUpdated: document.getElementById("last-updated"),
    liveRefreshPill: document.getElementById("live-refresh-pill"),
    liveRefreshToggle: document.getElementById("live-refresh-toggle"),
    liveRefreshLabel: document.getElementById("live-refresh-label"),
    refreshInterval: document.getElementById("refresh-interval"),
    textSizeToggleBtn: document.getElementById("text-size-toggle-btn"),
    themeToggleBtn: document.getElementById("theme-toggle-btn"),
    themeIconSun: document.getElementById("theme-icon-sun"),
    themeIconMoon: document.getElementById("theme-icon-moon"),
    refreshBtn: document.getElementById("refresh-btn"),
    ticketsNavBtn: document.getElementById("tickets-nav-btn"),
    bossOpenTicketsBtn: document.getElementById("boss-open-tickets-btn"),
    projectModalVersionBadge: document.getElementById("project-modal-version-badge"),
    projectModalDocsSection: document.getElementById("project-modal-docs-section"),
    projectModalTabReadme: document.getElementById("project-modal-tab-readme"),
    projectModalTabChangelog: document.getElementById("project-modal-tab-changelog"),
    projectModalDocsBody: document.getElementById("project-modal-docs-body"),
    globalErrorBanner: document.getElementById("global-error-banner"),
    boardLightbox: document.getElementById("board-screenshot-lightbox"),
    boardLightboxBackdrop: document.getElementById("board-lightbox-backdrop"),
    boardLightboxTitle: document.getElementById("board-lightbox-title"),
    boardLightboxCounter: document.getElementById("board-lightbox-counter"),
    boardLightboxPrev: document.getElementById("board-lightbox-prev"),
    boardLightboxNext: document.getElementById("board-lightbox-next"),
    boardLightboxOpenRaw: document.getElementById("board-lightbox-open-raw"),
    boardLightboxClose: document.getElementById("board-lightbox-close"),
    boardLightboxImg: document.getElementById("board-lightbox-img"),
    boardLightboxStrip: document.getElementById("board-lightbox-strip"),

    tabButtons: Array.from(document.querySelectorAll(".tab-btn[data-tab]")),
    tabPanels: {
      overview: document.getElementById("panel-tab-overview"),
      boss: document.getElementById("panel-tab-boss"),
      "ui-designer": document.getElementById("panel-tab-ui-designer"),
      dev: document.getElementById("panel-tab-dev"),
      qa: document.getElementById("panel-tab-qa"),
      "ui-grader": document.getElementById("panel-tab-ui-grader"),
    },
    agentContainers: {
      boss: document.getElementById("boss-agent-core"),
      "ui-designer": document.getElementById("panel-tab-ui-designer"),
      dev: document.getElementById("panel-tab-dev"),
      qa: document.getElementById("panel-tab-qa"),
      "ui-grader": document.getElementById("panel-tab-ui-grader"),
    },
    tabStatusOverview: document.getElementById("tab-status-overview"),
    tabStatusBadges: {
      boss: document.getElementById("tab-status-boss"),
      "ui-designer": document.getElementById("tab-status-ui-designer"),
      dev: document.getElementById("tab-status-dev"),
      qa: document.getElementById("tab-status-qa"),
      "ui-grader": document.getElementById("tab-status-ui-grader"),
    },

    overviewActiveCrews: document.getElementById("overview-active-crews"),
    overviewActiveCrewsBadge: document.getElementById("overview-active-crews-badge"),
    overviewActiveCrewsNotice: document.getElementById("overview-active-crews-notice"),
    overviewActiveCrewsGrid: document.getElementById("overview-active-crews-grid"),
    overviewStandaloneAgents: document.getElementById("overview-standalone-agents"),
    overviewAutopilotControls: document.getElementById("overview-autopilot-controls"),
    overviewAutopilotToggleWrap: document.getElementById("overview-autopilot-toggle-wrap"),
    overviewAutopilotDot: document.getElementById("overview-autopilot-dot"),
    overviewAutopilotLabel: document.getElementById("overview-autopilot-label"),
    overviewAutopilotSwitch: document.getElementById("overview-autopilot-switch"),
    overviewAutopilotMeta: document.getElementById("overview-autopilot-meta"),
    overviewAutopilotSweepWrap: document.getElementById("overview-autopilot-sweep-wrap"),
    overviewAutopilotSweepBtn: document.getElementById("overview-autopilot-sweep-btn"),

    overviewTimeline: document.getElementById("overview-activity-timeline"),
    timelineMetricUtil: document.getElementById("timeline-metric-util"),
    timelineMetricCompute: document.getElementById("timeline-metric-compute"),
    timelineMetricNet: document.getElementById("timeline-metric-net"),
    timelineNotice: document.getElementById("timeline-notice"),
    timelineViewport: document.getElementById("timeline-viewport"),
    timelineScroller: document.getElementById("timeline-scroller"),
    timelineCanvas: document.getElementById("timeline-canvas"),
    timelineAxisTrack: document.getElementById("timeline-axis-track"),
    timelineLanesBody: document.getElementById("timeline-lanes-body"),
    timelineEmptyOverlay: document.getElementById("timeline-empty-overlay"),
    timelineZoomOut: document.getElementById("timeline-zoom-out"),
    timelineZoomIn: document.getElementById("timeline-zoom-in"),
    timelineSnapNow: document.getElementById("timeline-snap-now"),
    timelineRangeButtons: Array.from(
      document.querySelectorAll(".timeline-range-btn[data-timeline-hours]")
    ),

    bossActiveCrews: document.getElementById("boss-active-crews"),
    bossActiveCrewsDot: document.getElementById("boss-active-crews-dot"),
    bossActiveCrewsSummary: document.getElementById("boss-active-crews-summary"),
    bossActiveCrewsBadge: document.getElementById("boss-active-crews-badge"),
    bossActiveCrewsNotice: document.getElementById("boss-active-crews-notice"),
    bossActiveCrewsGrid: document.getElementById("boss-active-crews-grid"),
    bossAutopilotControls: document.getElementById("boss-autopilot-controls"),
    bossAutopilotToggleWrap: document.getElementById("boss-autopilot-toggle-wrap"),
    bossAutopilotDot: document.getElementById("boss-autopilot-dot"),
    bossAutopilotLabel: document.getElementById("boss-autopilot-label"),
    bossAutopilotSwitch: document.getElementById("boss-autopilot-switch"),
    bossAutopilotMeta: document.getElementById("boss-autopilot-meta"),
    bossAutopilotSweepWrap: document.getElementById("boss-autopilot-sweep-wrap"),
    bossAutopilotSweepBtn: document.getElementById("boss-autopilot-sweep-btn"),
    bossTicketsPanel: document.getElementById("boss-tickets-panel"),
    bossTicketsSummary: document.getElementById("boss-tickets-summary"),
    bossTicketsStatusBadge: document.getElementById("boss-tickets-status-badge"),
    bossTicketsNotice: document.getElementById("boss-tickets-notice"),
    bossTicketsStatusBar: document.getElementById("boss-tickets-status-bar"),
    bossTicketList: document.getElementById("boss-ticket-list"),
    bossTicketListDisclosure: document.getElementById("boss-ticket-list-disclosure"),
    bossMobileDetailBar: document.getElementById("boss-mobile-detail-bar"),
    bossMobileBackBtn: document.getElementById("boss-mobile-back-btn"),
    bossMobileDetailTicketKey: document.getElementById("boss-mobile-detail-ticket-key"),
    bossDialogueEmpty: document.getElementById("boss-dialogue-empty"),
    bossDialogueDetail: document.getElementById("boss-dialogue-detail"),
    bossTicketKey: document.getElementById("boss-ticket-key"),
    bossTicketProject: document.getElementById("boss-ticket-project"),
    bossTicketType: document.getElementById("boss-ticket-type"),
    bossTicketStatus: document.getElementById("boss-ticket-status"),
    bossTicketDuration: document.getElementById("boss-ticket-duration"),
    bossTicketTitle: document.getElementById("boss-ticket-title"),
    bossTicketBranchRow: document.getElementById("boss-ticket-branch-row"),
    bossStartCrewBtn: document.getElementById("boss-start-crew-btn"),
    bossBumpTicketBtn: document.getElementById("boss-bump-ticket-btn"),
    bossReopenTicketBtn: document.getElementById("boss-reopen-ticket-btn"),
    bossRerunDoneWrap: document.getElementById("boss-rerun-done-wrap"),
    bossRerunDoneBtn: document.getElementById("boss-rerun-done-btn"),
    bossRerunDoneConfirm: document.getElementById("boss-rerun-done-confirm"),
    bossRerunDoneConfirmBtn: document.getElementById("boss-rerun-done-confirm-btn"),
    bossRerunDoneCancelBtn: document.getElementById("boss-rerun-done-cancel-btn"),
    bossCrewSkipToggle: document.getElementById("boss-crew-skip-toggle"),
    bossCrewSkipUi: document.getElementById("boss-crew-skip-ui"),
    bossCrewMeta: document.getElementById("boss-crew-meta"),
    bossCrewStatusBadge: document.getElementById("boss-crew-status-badge"),
    bossCrewStepper: document.getElementById("boss-crew-stepper"),
    bossCrewStepperList: document.getElementById("boss-crew-stepper-list"),
    bossWorkflowGraph: document.getElementById("boss-workflow-graph"),
    bossCrewFriction: document.getElementById("boss-crew-friction"),
    bossCrewFrictionLabel: document.getElementById("boss-crew-friction-label"),
    bossCrewFrictionText: document.getElementById("boss-crew-friction-text"),
    bossCrewFrictionActions: document.getElementById("boss-crew-friction-actions"),
    bossCrewFrictionCta: document.getElementById("boss-crew-friction-cta"),
    bossCrewNotice: document.getElementById("boss-crew-notice"),
    bossCrewLogBox: document.getElementById("boss-crew-log-box"),
    bossCrewLogDetails: document.getElementById("boss-crew-log-details"),
    bossCrewLogMeta: document.getElementById("boss-crew-log-meta"),
    bossCrewLogTail: document.getElementById("boss-crew-log-tail"),
    bossTicketDescription: document.getElementById("boss-ticket-description"),
    bossTicketDescriptionActions: document.getElementById("boss-ticket-description-actions"),
    bossDialogueModeChat: document.getElementById("boss-dialogue-mode-chat"),
    bossDialogueModeAll: document.getElementById("boss-dialogue-mode-all"),
    bossDialogueHeading: document.getElementById("boss-dialogue-heading"),
    bossDialogueTriageStatus: document.getElementById("boss-dialogue-triage-status"),
    bossDialogueCount: document.getElementById("boss-dialogue-count"),
    bossDialogueExpandBtn: document.getElementById("boss-dialogue-expand-btn"),
    bossDialogueViewport: document.getElementById("boss-dialogue-viewport"),
    bossDialogueDisclosureBar: document.getElementById("boss-dialogue-disclosure-bar"),
    bossDialogueThread: document.getElementById("boss-dialogue-thread"),
    bossDialogueJumpLatest: document.getElementById("boss-dialogue-jump-latest"),
    bossDialogueModalBackdrop: document.getElementById("boss-dialogue-modal-backdrop"),
    bossDialogueModal: document.getElementById("boss-dialogue-modal"),
    bossDialogueModalKey: document.getElementById("boss-dialogue-modal-key"),
    bossDialogueModalTitle: document.getElementById("boss-dialogue-modal-title"),
    bossDialogueModalModeChat: document.getElementById("boss-dialogue-modal-mode-chat"),
    bossDialogueModalModeAll: document.getElementById("boss-dialogue-modal-mode-all"),
    bossDialogueModalCount: document.getElementById("boss-dialogue-modal-count"),
    bossDialogueModalClose: document.getElementById("boss-dialogue-modal-close"),
    bossDialogueModalBody: document.getElementById("boss-dialogue-modal-body"),
    bossDialogueModalThread: document.getElementById("boss-dialogue-modal-thread"),
    bossDialogueError: document.getElementById("boss-dialogue-error"),
    bossDialogueForm: document.getElementById("boss-dialogue-form"),
    bossDialogueRole: document.getElementById("boss-dialogue-role"),
    bossAskReasoningBtn: document.getElementById("boss-ask-reasoning-btn"),
    bossDialogueModeWrite: document.getElementById("boss-dialogue-mode-write"),
    bossDialogueModePreview: document.getElementById("boss-dialogue-mode-preview"),
    bossDialogueInput: document.getElementById("boss-dialogue-input"),
    bossDialoguePreview: document.getElementById("boss-dialogue-preview"),
    bossDialogueSubmitBtn: document.getElementById("boss-dialogue-submit-btn"),
    bossAgentDetails: document.getElementById("boss-agent-details"),
    bossAgentDetailsMeta: document.getElementById("boss-agent-details-meta"),

    metricsSource: document.getElementById("metrics-source"),
    metricsStatusBadge: document.getElementById("metrics-status-badge"),
    metricsWindowSwitch: document.getElementById("metrics-window-switch"),
    metricsReportBtn: document.getElementById("metrics-report-btn"),
    metricsReportBackdrop: document.getElementById("metrics-report-backdrop"),
    metricsReportModal: document.getElementById("metrics-report-modal"),
    metricsReportClose: document.getElementById("metrics-report-close"),
    metricsReportMeta: document.getElementById("metrics-report-meta"),
    metricsReportWindowSwitch: document.getElementById("metrics-report-window-switch"),
    metricsReportCsvBtn: document.getElementById("metrics-report-csv-btn"),
    metricsReportError: document.getElementById("metrics-report-error"),
    metricsReportBody: document.getElementById("metrics-report-body"),
    metricsNotice: document.getElementById("metrics-notice"),
    metricsBody: document.getElementById("metrics-body"),

    workspacesSummary: document.getElementById("workspaces-summary"),
    workspacesStatusBadge: document.getElementById("workspaces-status-badge"),
    workspacesNotice: document.getElementById("workspaces-notice"),
    workspacesBody: document.getElementById("workspaces-body"),

    telemetrySummary: document.getElementById("telemetry-summary"),
    telemetryStatusBadge: document.getElementById("telemetry-status-badge"),
    telemetryNotice: document.getElementById("telemetry-notice"),
    kpiCardShipped: document.getElementById("kpi-card-shipped"),
    kpiShippedValue: document.getElementById("kpi-shipped-value"),
    kpiShippedSub: document.getElementById("kpi-shipped-sub"),
    kpiCardVelocity: document.getElementById("kpi-card-velocity"),
    kpiVelocityValue: document.getElementById("kpi-velocity-value"),
    kpiVelocitySub: document.getElementById("kpi-velocity-sub"),
    kpiCardGates: document.getElementById("kpi-card-gates"),
    kpiGatesValue: document.getElementById("kpi-gates-value"),
    kpiGatesSub: document.getElementById("kpi-gates-sub"),
    kpiCardFriction: document.getElementById("kpi-card-friction"),
    kpiFrictionValue: document.getElementById("kpi-friction-value"),
    kpiFrictionSub: document.getElementById("kpi-friction-sub"),
    filterProject: document.getElementById("filter-project"),
    filterRole: document.getElementById("filter-role"),
    filterCrew: document.getElementById("filter-crew"),
    filterStatus: document.getElementById("filter-status"),
    filterResetBtn: document.getElementById("filter-reset-btn"),
    telemetryTableBody: document.getElementById("telemetry-table-body"),
    telemetryDisclosureBar: document.getElementById("telemetry-disclosure-bar"),

    workloadsPanel: document.querySelector(".panel-workloads"),
    workloadsUser: document.getElementById("workloads-user"),
    workloadsStatusBadge: document.getElementById("workloads-status-badge"),
    workloadsNotice: document.getElementById("workloads-notice"),
    countPytest: document.getElementById("count-pytest"),
    countChromium: document.getElementById("count-chromium"),
    countPodman: document.getElementById("count-podman"),
    workloadsViewResources: document.getElementById("workloads-view-resources"),
    workloadsViewCommands: document.getElementById("workloads-view-commands"),
    workloadsFreezeBtn: document.getElementById("workloads-freeze-btn"),
    workloadsClearBtn: document.getElementById("workloads-clear-btn"),
    workloadsList: document.getElementById("workloads-list"),

    localServicesPanel: document.getElementById("panel-local-services"),
    localServicesStatusBadge: document.getElementById("local-services-status-badge"),
    localServicesBody: document.getElementById("local-services-body"),

    containersPanel: document.getElementById("panel-containers"),
    containersStatusBadge: document.getElementById("containers-status-badge"),
    containersBody: document.getElementById("containers-body"),

    footerGitCommit: document.getElementById("footer-git-commit"),
    footerHostUptime: document.getElementById("footer-host-uptime"),

    projectOverviewBackdrop: document.getElementById("project-overview-backdrop"),
    projectOverviewModal: document.getElementById("project-overview-modal"),
    projectModalTitle: document.getElementById("project-modal-title"),
    projectModalServiceBadge: document.getElementById("project-modal-service-badge"),
    projectModalOpenApp: document.getElementById("project-modal-open-app"),
    projectModalClose: document.getElementById("project-modal-close"),
    projectModalError: document.getElementById("project-modal-error"),
    projectModalBody: document.getElementById("project-modal-body"),
    projectModalDescription: document.getElementById("project-modal-description"),
    projectModalGitBody: document.getElementById("project-modal-git-body"),
    projectModalTicketsBody: document.getElementById("project-modal-tickets-body"),
    projectModalViewBoss: document.getElementById("project-modal-view-boss"),
    projectModalCrewStrip: document.getElementById("project-modal-crew-strip"),
    projectModalDesignStrip: document.getElementById("project-modal-design-strip"),
    projectModalDesignChip: document.getElementById("project-modal-design-chip"),
    projectModalOpenDesignStudio: document.getElementById("project-modal-open-design-studio"),
    projectModalSecChip: document.getElementById("project-modal-sec-chip"),
    projectModalSecTicketsToggle: document.getElementById("project-modal-sec-tickets-toggle"),
    projectModalSecViewBtn: document.getElementById("project-modal-sec-view-btn"),
    projectModalSecRunBtn: document.getElementById("project-modal-sec-run-btn"),
    secAuditBackdrop: document.getElementById("sec-audit-backdrop"),
    secAuditModal: document.getElementById("sec-audit-modal"),
    secAuditProjectBadge: document.getElementById("sec-audit-project-badge"),
    secAuditUpdatedMeta: document.getElementById("sec-audit-updated-meta"),
    secAuditViewSwitch: document.getElementById("sec-audit-view-switch"),
    secAuditFontBtn: document.getElementById("sec-audit-font-btn"),
    secAuditClose: document.getElementById("sec-audit-close"),
    secAuditToolbar: document.getElementById("sec-audit-toolbar"),
    secAuditSeverityFilters: document.getElementById("sec-audit-severity-filters"),
    secAuditScopeSwitch: document.getElementById("sec-audit-scope-switch"),
    secAuditTicketsHighBtn: document.getElementById("sec-audit-tickets-high-btn"),
    secAuditFixHighBtn: document.getElementById("sec-audit-fix-high-btn"),
    secAuditFeedback: document.getElementById("sec-audit-feedback"),
    secAuditBody: document.getElementById("sec-audit-body"),
    projectModalDownloadsBody: document.getElementById("project-modal-downloads-body"),
    projectModalArchiveSection: document.getElementById("project-modal-archive-section"),
    projectModalArchiveActions: document.getElementById("project-modal-archive-actions"),
    archivedProjectsBtn: document.getElementById("archived-projects-btn"),
    archivedProjectsBackdrop: document.getElementById("archived-projects-backdrop"),
    archivedProjectsModal: document.getElementById("archived-projects-modal"),
    archivedProjectsClose: document.getElementById("archived-projects-close"),
    archivedProjectsCountBadge: document.getElementById("archived-projects-count-badge"),
    archivedProjectsError: document.getElementById("archived-projects-error"),
    archivedProjectsList: document.getElementById("archived-projects-list"),

    dsBackdrop: document.getElementById("design-studio-backdrop"),
    dsModal: document.getElementById("design-studio-modal"),
    dsProjectNameChip: document.getElementById("ds-project-name-chip"),
    dsUnsavedBadge: document.getElementById("ds-unsaved-badge"),
    dsModalClose: document.getElementById("ds-modal-close"),
    dsModeButtons: [
      document.getElementById("ds-mode-pragmatic-dark"),
      document.getElementById("ds-mode-pragmatic-light"),
      document.getElementById("ds-mode-custom"),
    ].filter(Boolean),
    dsStepBar: document.getElementById("ds-step-bar"),
    dsAlertBanner: document.getElementById("ds-alert-banner"),
    dsAlertText: document.getElementById("ds-alert-text"),
    dsAlertDismiss: document.getElementById("ds-alert-dismiss"),
    dsStagePragmatic: document.getElementById("ds-stage-pragmatic"),
    dsPragmaticPreviewLabel: document.getElementById("ds-pragmatic-preview-label"),
    dsPragmaticMiniUi: document.getElementById("ds-pragmatic-mini-ui"),
    dsPragmaticSwatches: document.getElementById("ds-pragmatic-swatches"),
    dsPragmaticHeading: document.getElementById("ds-pragmatic-heading"),
    dsPragmaticDesc: document.getElementById("ds-pragmatic-desc"),
    dsPragmaticFileFact: document.getElementById("ds-pragmatic-file-fact"),
    dsPragmaticRestyleSwitch: document.getElementById("ds-pragmatic-restyle-switch"),
    dsStageStep1: document.getElementById("ds-stage-step-1"),
    dsMoodGrid: document.getElementById("ds-mood-grid"),
    dsVibeInput: document.getElementById("ds-vibe-input"),
    dsCustomThemeLight: document.getElementById("ds-custom-theme-light"),
    dsCustomThemeDark: document.getElementById("ds-custom-theme-dark"),
    dsStageStep2: document.getElementById("ds-stage-step-2"),
    dsUrlForm: document.getElementById("ds-url-form"),
    dsUrlInput: document.getElementById("ds-url-input"),
    dsUrlList: document.getElementById("ds-url-list"),
    dsRefDropzone: document.getElementById("ds-ref-dropzone"),
    dsRefFileInput: document.getElementById("ds-ref-file-input"),
    dsRefGrid: document.getElementById("ds-ref-grid"),
    dsStageStep3: document.getElementById("ds-stage-step-3"),
    dsStep3Grid: document.getElementById("ds-step3-grid"),
    dsStep3TabChat: document.getElementById("ds-step3-tab-chat"),
    dsStep3TabBrief: document.getElementById("ds-step3-tab-brief"),
    dsChatLog: document.getElementById("ds-chat-log"),
    dsChatForm: document.getElementById("ds-chat-form"),
    dsChatInput: document.getElementById("ds-chat-input"),
    dsChatSendBtn: document.getElementById("ds-chat-send-btn"),
    dsBriefThemeChip: document.getElementById("ds-brief-theme-chip"),
    dsBriefSwatches: document.getElementById("ds-brief-swatches"),
    dsBriefTypography: document.getElementById("ds-brief-typography"),
    dsBriefMood: document.getElementById("ds-brief-mood"),
    dsBriefRules: document.getElementById("ds-brief-rules"),
    dsStageStep4: document.getElementById("ds-stage-step-4"),
    dsStep4SummaryMeta: document.getElementById("ds-step4-summary-meta"),
    dsBrandModePreview: document.getElementById("ds-brand-mode-preview"),
    dsBrandModeEdit: document.getElementById("ds-brand-mode-edit"),
    dsBrandPreviewBox: document.getElementById("ds-brand-preview-box"),
    dsBrandEditTextarea: document.getElementById("ds-brand-edit-textarea"),
    dsCustomRestyleSwitch: document.getElementById("ds-custom-restyle-switch"),
    dsCustomRestyleSub: document.getElementById("ds-custom-restyle-sub"),
    dsFooterBackBtn: document.getElementById("ds-footer-back-btn"),
    dsFooterHint: document.getElementById("ds-footer-hint"),
    dsFooterCancelBtn: document.getElementById("ds-footer-cancel-btn"),
    dsFooterPrimaryBtn: document.getElementById("ds-footer-primary-btn"),

    uberAgentToggleBtn: document.getElementById("uber-agent-toggle-btn"),
    uberAgentTriggerDot: document.getElementById("uber-agent-trigger-dot"),
    uberAgentDrawer: document.getElementById("uber-agent-drawer"),
    uberAgentChatTitle: document.getElementById("uber-agent-chat-title"),
    uberAgentNewChatBtn: document.getElementById("uber-agent-new-chat-btn"),
    uberAgentCloseBtn: document.getElementById("uber-agent-close-btn"),
    uberAgentResetConfirm: document.getElementById("uber-agent-reset-confirm"),
    uberAgentResetConfirmBtn: document.getElementById("uber-agent-reset-confirm-btn"),
    uberAgentResetCancelBtn: document.getElementById("uber-agent-reset-cancel-btn"),
    uberAgentThread: document.getElementById("uber-agent-thread"),
    uberAgentScrollBottomBtn: document.getElementById("uber-agent-scroll-bottom-btn"),
    uberAgentError: document.getElementById("uber-agent-error"),
    uberAgentErrorText: document.getElementById("uber-agent-error-text"),
    uberAgentErrorDismiss: document.getElementById("uber-agent-error-dismiss"),
    uberAgentComposerForm: document.getElementById("uber-agent-composer-form"),
    uberAgentFileInput: document.getElementById("uber-agent-file-input"),
    uberAgentAttachmentsPreview: document.getElementById("uber-agent-attachments-preview"),
    uberAgentInput: document.getElementById("uber-agent-input"),
    uberAgentAttachBtn: document.getElementById("uber-agent-attach-btn"),
    uberAgentContextBtn: document.getElementById("uber-agent-context-btn"),
    uberAgentContextLabel: document.getElementById("uber-agent-context-label"),
    uberAgentSubmitBtn: document.getElementById("uber-agent-submit-btn"),
    uberAgentSubmitIcon: document.getElementById("uber-agent-submit-icon"),
    uberAgentLightbox: document.getElementById("uber-agent-lightbox"),
    uberAgentLightboxClose: document.getElementById("uber-agent-lightbox-close"),
    uberAgentLightboxImg: document.getElementById("uber-agent-lightbox-img"),
  };

  function el(tag, className, textContent) {
    const node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (textContent !== undefined && textContent !== null) {
      node.textContent = String(textContent);
    }
    return node;
  }

  let activeTooltipEl = null;
  let activeTooltipTrigger = null;

  function ensureDarkTooltipElement() {
    if (activeTooltipEl) {
      return activeTooltipEl;
    }
    const existing = document.getElementById("nostromo-tooltip");
    if (existing && existing.parentNode) {
      activeTooltipEl = existing;
      return activeTooltipEl;
    }
    const tip = el("div", "nostromo-tooltip hidden");
    tip.id = "nostromo-tooltip";
    tip.setAttribute("role", "tooltip");
    if (document.body && typeof document.body.appendChild === "function") {
      document.body.appendChild(tip);
    }
    activeTooltipEl = tip;
    return tip;
  }

  function hideDarkTooltip() {
    const prevTrigger = activeTooltipTrigger;
    activeTooltipTrigger = null;
    if (prevTrigger && typeof prevTrigger.getAttribute === "function") {
      const existing = String(prevTrigger.getAttribute("aria-describedby") || "").trim();
      if (existing) {
        const remaining = existing
          .split(/\s+/)
          .filter((token) => token && token !== "nostromo-tooltip");
        if (remaining.length > 0) {
          if (typeof prevTrigger.setAttribute === "function") {
            prevTrigger.setAttribute("aria-describedby", remaining.join(" "));
          }
        } else if (typeof prevTrigger.removeAttribute === "function") {
          prevTrigger.removeAttribute("aria-describedby");
        }
      }
    }
    if (!activeTooltipEl) {
      return;
    }
    activeTooltipEl.classList.add("hidden");
    activeTooltipEl.classList.remove("is-compact-hint");
    activeTooltipEl.textContent = "";
    if (activeTooltipEl.style) {
      activeTooltipEl.style.left = "0px";
      activeTooltipEl.style.top = "0px";
    }
  }

  function positionDarkTooltip(trigger, tip) {
    if (
      !trigger ||
      !tip ||
      !tip.style ||
      typeof trigger.getBoundingClientRect !== "function" ||
      typeof tip.getBoundingClientRect !== "function"
    ) {
      return;
    }
    // Reset coordinates before measuring so CSS shrink-to-fit never constrains width to a stale right-edge `left`.
    tip.style.left = "0px";
    tip.style.top = "0px";
    const margin = 8;
    const rect = trigger.getBoundingClientRect();
    const tipRect = tip.getBoundingClientRect();
    const vw = typeof window.innerWidth === "number" && window.innerWidth > 0 ? window.innerWidth : 1440;
    const vh = typeof window.innerHeight === "number" && window.innerHeight > 0 ? window.innerHeight : 900;

    let top = rect.top - tipRect.height - margin;
    if (top < margin) {
      top = rect.bottom + margin;
    }
    const maxTop = Math.max(margin, vh - tipRect.height - margin);
    top = Math.floor(Math.max(margin, Math.min(top, maxTop)));

    let left = rect.left + (rect.width - tipRect.width) / 2;
    const maxLeft = Math.max(margin, vw - tipRect.width - margin);
    left = Math.floor(Math.max(margin, Math.min(left, maxLeft)));

    tip.style.top = `${top}px`;
    tip.style.left = `${left}px`;
  }

  function showDarkTooltip(trigger) {
    if (!trigger || typeof trigger.getAttribute !== "function") {
      return;
    }
    const text = String(trigger.getAttribute("data-tooltip") || "").trim();
    if (!text) {
      hideDarkTooltip();
      return;
    }
    if (activeTooltipTrigger && activeTooltipTrigger !== trigger) {
      const prevTrigger = activeTooltipTrigger;
      if (typeof prevTrigger.getAttribute === "function") {
        const prevExisting = String(prevTrigger.getAttribute("aria-describedby") || "").trim();
        if (prevExisting) {
          const remaining = prevExisting
            .split(/\s+/)
            .filter((token) => token && token !== "nostromo-tooltip");
          if (remaining.length > 0) {
            if (typeof prevTrigger.setAttribute === "function") {
              prevTrigger.setAttribute("aria-describedby", remaining.join(" "));
            }
          } else if (typeof prevTrigger.removeAttribute === "function") {
            prevTrigger.removeAttribute("aria-describedby");
          }
        }
      }
    }
    const tip = ensureDarkTooltipElement();
    activeTooltipTrigger = trigger;
    if (typeof trigger.setAttribute === "function") {
      const existing = String(trigger.getAttribute("aria-describedby") || "").trim();
      const tokens = existing ? existing.split(/\s+/).filter(Boolean) : [];
      if (!tokens.includes("nostromo-tooltip")) {
        tokens.push("nostromo-tooltip");
        trigger.setAttribute("aria-describedby", tokens.join(" "));
      }
    }
    const isCompactHint =
      (typeof trigger.getAttribute === "function" &&
        trigger.getAttribute("data-tooltip-compact") === "true") ||
      Boolean(typeof trigger.closest === "function" && trigger.closest("#panel-containers"));
    if (isCompactHint) {
      tip.classList.add("is-compact-hint");
    } else {
      tip.classList.remove("is-compact-hint");
    }
    tip.textContent = text;
    tip.classList.remove("hidden");
    positionDarkTooltip(trigger, tip);
  }

  function findTooltipTrigger(node) {
    let cur = node;
    while (cur && cur.nodeType === 1) {
      if (
        typeof cur.getAttribute === "function" &&
        String(cur.getAttribute("data-tooltip") || "").trim()
      ) {
        return cur;
      }
      cur = cur.parentElement || cur.parentNode;
    }
    return null;
  }

  function setCustomTooltip(node, tooltipText, ariaLabel = null) {
    if (!node) {
      return;
    }
    if (typeof node.removeAttribute === "function") {
      node.removeAttribute("title");
    }
    const cleaned = tooltipText === null || tooltipText === undefined ? "" : String(tooltipText).trim();
    if (cleaned) {
      if (typeof node.setAttribute === "function") {
        node.setAttribute("data-tooltip", cleaned);
      }
    } else if (typeof node.removeAttribute === "function") {
      node.removeAttribute("data-tooltip");
    }
    if (ariaLabel !== null && ariaLabel !== undefined) {
      const cleanedAria = String(ariaLabel).trim();
      if (cleanedAria && typeof node.setAttribute === "function") {
        node.setAttribute("aria-label", cleanedAria);
      }
    }
    if (typeof activeTooltipTrigger !== "undefined" && activeTooltipTrigger === node) {
      if (cleaned) {
        if (
          typeof ensureDarkTooltipElement === "function" &&
          typeof positionDarkTooltip === "function"
        ) {
          const tip = ensureDarkTooltipElement();
          tip.textContent = cleaned;
          tip.classList.remove("hidden");
          positionDarkTooltip(node, tip);
        }
      } else if (typeof hideDarkTooltip === "function") {
        hideDarkTooltip();
      }
    }
  }

  function initDarkTooltipController() {
    if (typeof document.addEventListener !== "function") {
      return;
    }
    document.addEventListener("mouseover", (event) => {
      const trigger = findTooltipTrigger(event && event.target);
      if (trigger) {
        showDarkTooltip(trigger);
      }
    });
    document.addEventListener("mouseout", (event) => {
      if (!activeTooltipTrigger) {
        return;
      }
      const nextTrigger = findTooltipTrigger(event && event.relatedTarget);
      if (nextTrigger && nextTrigger === activeTooltipTrigger) {
        return;
      }
      if (nextTrigger) {
        showDarkTooltip(nextTrigger);
      } else {
        hideDarkTooltip();
      }
    });
    document.addEventListener("focusin", (event) => {
      const trigger = findTooltipTrigger(event && event.target);
      if (!trigger) {
        hideDarkTooltip();
        return;
      }
      if (typeof trigger.matches === "function") {
        let isFocusVisible = true;
        try {
          isFocusVisible = trigger.matches(":focus-visible");
        } catch {
          isFocusVisible = true;
        }
        if (!isFocusVisible) {
          hideDarkTooltip();
          return;
        }
      }
      showDarkTooltip(trigger);
    });
    document.addEventListener("focusout", (event) => {
      const nextTrigger = findTooltipTrigger(event && event.relatedTarget);
      if (nextTrigger && nextTrigger === activeTooltipTrigger) {
        return;
      }
      hideDarkTooltip();
    });
    document.addEventListener("pointerdown", hideDarkTooltip, true);
    if (typeof window.addEventListener === "function") {
      window.addEventListener("scroll", hideDarkTooltip, true);
      window.addEventListener("resize", () => {
        hideDarkTooltip();
        if (state.activeTab === "boss" && typeof scheduleWorkflowBounceAlignment === "function") {
          const graphEl = els.bossWorkflowGraph || document.getElementById("boss-workflow-graph");
          scheduleWorkflowBounceAlignment(graphEl);
        }
      });
    }
  }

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

  const TICKET_STATUS_LABELS = Object.assign(Object.create(null), {
    open: "Open",
    in_progress: "In Progress",
    in_review: "In Review",
    blocked: "Blocked",
    done: "Done",
  });

  const TICKET_TYPE_LABELS = Object.assign(Object.create(null), {
    feature: "Feature",
    bug: "Bug",
    task: "Task",
  });

  const TIMELINE_KIND_LABELS = Object.assign(Object.create(null), {
    comment: "Comment",
    spec: "Spec",
    design: "Design",
    handoff: "Handoff",
    qa_report: "QA Report",
    ui_grade: "UI Grade",
    status_change: "Status Change",
    git_event: "Git Event",
  });

  const ACTOR_ROLE_LABELS = Object.assign(Object.create(null), {
    boss: "Boss",
    user: "Author",
    dev: "Dev",
    qa: "QA",
    "ui-grader": "UI Grader",
    ui_grader: "UI Grader",
    "ui-designer": "UI Designer",
    ui_designer: "UI Designer",
    system: "System",
  });

  const HUMAN_LABEL_ACRONYMS = new Set(["qa", "ui", "api", "css", "html", "id", "url", "ci", "cd"]);

  function formatHumanEnumLabel(rawValue, canonicalMap, fallback = "—") {
    const raw = rawValue === null || rawValue === undefined ? "" : String(rawValue).trim();
    if (!raw) {
      return fallback;
    }
    const key = raw.toLowerCase();
    if (canonicalMap && canonicalMap[key]) {
      return canonicalMap[key];
    }
    const words = key.split(/[_\-\s]+/).filter(Boolean);
    if (words.length === 0) {
      return fallback;
    }
    return words
      .map((word) =>
        HUMAN_LABEL_ACRONYMS.has(word)
          ? word.toUpperCase()
          : word.charAt(0).toUpperCase() + word.slice(1)
      )
      .join(" ");
  }

  const STATUS_CHANGE_FROM_TO_RE =
    /\b(Status\s+changed\s+from\s+)(`?)([A-Za-z0-9][A-Za-z0-9_-]*)\2(\s+to\s+)(`?)([A-Za-z0-9][A-Za-z0-9_-]*)\5/gi;
  const STATUS_CHANGE_TO_RE =
    /\b(Status\s+changed\s+to\s+)(`?)([A-Za-z0-9][A-Za-z0-9_-]*)\2/gi;

  function formatTicketStatusLabel(status) {
    return formatHumanEnumLabel(status, TICKET_STATUS_LABELS);
  }

  function formatStatusChangeContent(content) {
    if (content === null || content === undefined) {
      return "";
    }
    const raw = String(content);
    if (!raw) {
      return "";
    }
    return raw
      .replace(
        STATUS_CHANGE_FROM_TO_RE,
        (_match, prefix, _fromTick, fromStatus, connector, _toTick, toStatus) =>
          `${prefix}${formatTicketStatusLabel(fromStatus)}${connector}${formatTicketStatusLabel(toStatus)}`
      )
      .replace(
        STATUS_CHANGE_TO_RE,
        (_match, prefix, _toTick, toStatus) => `${prefix}${formatTicketStatusLabel(toStatus)}`
      );
  }

  function formatTicketTypeLabel(type) {
    return formatHumanEnumLabel(type, TICKET_TYPE_LABELS);
  }

  function formatTimelineKindLabel(kind) {
    return formatHumanEnumLabel(kind, TIMELINE_KIND_LABELS, "");
  }

  function formatActorRoleLabel(role) {
    return formatHumanEnumLabel(role, ACTOR_ROLE_LABELS);
  }

  const NOTE_TECH_TOKEN_RE =
    /uv run (?:pytest|ruff format --check|ruff format|ruff check|ruff)|Cache-Control:\s*no-cache|\b(?:feat|fix|task|chore)\/[A-Za-z0-9_.-]+|\b(?:UI-DEF|TKT|AC|QA|UI|DES|DEF)-\d+\b|\/(?:api|static)\/[A-Za-z0-9_./?=&%-]+|(?:\.agent-board|src|tests)\/[A-Za-z0-9_./-]+|\b(?:runs\.jsonl|app\.js|styles\.css|index\.html|SPEC\.md|DESIGN\.md|DEV_HANDOFF\.md|QA_REPORT\.md|UI_GRADE\.md)\b|\b(?=[0-9a-f]{7}\b)(?=[0-9a-f]*[0-9])(?=[0-9a-f]*[a-f])[0-9a-f]{7}\b/g;

  const NOTE_ABBREV_RE = /(?:^|[\s(])(?:e\.g|i\.e|vs|etc|fig|no|v\d+)$/i;
  const NOTE_VERDICT_PAREN_RE = /^(PASS|FAIL|OK|ERROR|WARN)\s*\(/i;
  const NOTE_VERDICT_SENTENCE_RE = /^(PASS|FAIL|OK|ERROR|WARN)\.\s+/i;

  function hasMultilineMarkdownStructure(text) {
    if (!text || !text.includes("\n")) {
      return false;
    }
    const lines = text.split("\n");
    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];
      if (
        MD_FENCE_OPEN_RE.test(line) ||
        MD_HEADING_RE.test(line) ||
        MD_BLOCKQUOTE_RE.test(line) ||
        parseMarkdownListItem(line) !== null ||
        isMarkdownTableStart(lines, i)
      ) {
        return true;
      }
    }
    return false;
  }

  function findFirstTopLevelColon(text) {
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    let parenDepth = 0;
    let bracketDepth = 0;
    const limit = Math.min(text.length - 1, 260);
    for (let i = 0; i < limit; i += 1) {
      const ch = text[i];
      if (ch === "`") {
        let runEnd = i + 1;
        while (runEnd < text.length && text[runEnd] === "`") {
          runEnd += 1;
        }
        const closePos = findNextBacktickRun(runsByLen, runEnd - i, runEnd);
        i = closePos !== -1 ? closePos + (runEnd - i) - 1 : runEnd - 1;
        continue;
      }
      if (ch === "(") {
        parenDepth += 1;
      } else if (ch === ")") {
        parenDepth = Math.max(0, parenDepth - 1);
      } else if (ch === "[") {
        bracketDepth += 1;
      } else if (ch === "]") {
        bracketDepth = Math.max(0, bracketDepth - 1);
      } else if (
        ch === ":" &&
        parenDepth === 0 &&
        bracketDepth === 0 &&
        i >= 10 &&
        text[i + 1] === " "
      ) {
        return i;
      }
    }
    return -1;
  }

  function splitTopLevelClauses(text, delimiterChar) {
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    const clauses = [];
    let parenDepth = 0;
    let bracketDepth = 0;
    let start = 0;

    const pushSlice = (endIdx) => {
      const cleaned = text
        .slice(start, endIdx)
        .trim()
        .replace(/^[;.\s]+/, "")
        .trim();
      if (cleaned && /[A-Za-z0-9]/.test(cleaned)) {
        clauses.push(cleaned);
      }
    };

    for (let i = 0; i < text.length; i += 1) {
      const ch = text[i];
      if (ch === "`") {
        let runEnd = i + 1;
        while (runEnd < text.length && text[runEnd] === "`") {
          runEnd += 1;
        }
        const closePos = findNextBacktickRun(runsByLen, runEnd - i, runEnd);
        i = closePos !== -1 ? closePos + (runEnd - i) - 1 : runEnd - 1;
        continue;
      }
      if (ch === "(") {
        parenDepth += 1;
        continue;
      }
      if (ch === ")") {
        parenDepth = Math.max(0, parenDepth - 1);
        continue;
      }
      if (ch === "[") {
        bracketDepth += 1;
        continue;
      }
      if (ch === "]") {
        bracketDepth = Math.max(0, bracketDepth - 1);
        continue;
      }
      if (parenDepth !== 0 || bracketDepth !== 0) {
        continue;
      }

      if (delimiterChar === ";" && ch === ";") {
        pushSlice(i);
        while (i + 1 < text.length && (text[i + 1] === ";" || text[i + 1] === " ")) {
          i += 1;
        }
        start = i + 1;
      } else if (delimiterChar === "." && ch === ".") {
        const prev = i > 0 ? text[i - 1] : "";
        const next = i + 1 < text.length ? text[i + 1] : "";
        if (prev === "." || next !== " ") {
          continue;
        }
        let nextWordIdx = i + 1;
        while (nextWordIdx < text.length && text[nextWordIdx] === " ") {
          nextWordIdx += 1;
        }
        if (nextWordIdx >= text.length) {
          continue;
        }
        const nextChar = text[nextWordIdx];
        if (!/[A-Z`]/.test(nextChar)) {
          continue;
        }
        const prefix = text.slice(start, i);
        if (NOTE_ABBREV_RE.test(prefix)) {
          continue;
        }
        pushSlice(i + 1);
        start = nextWordIdx;
        i = nextWordIdx - 1;
      }
    }

    if (start < text.length) {
      pushSlice(text.length);
    }
    return clauses;
  }

  function unwrapVerdictParenthetical(text) {
    const match = NOTE_VERDICT_PAREN_RE.exec(text);
    if (!match) {
      return null;
    }
    const openIdx = match[0].length - 1;
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    let depth = 0;
    let closeIdx = -1;
    for (let i = openIdx; i < text.length; i += 1) {
      const ch = text[i];
      if (ch === "`") {
        let runEnd = i + 1;
        while (runEnd < text.length && text[runEnd] === "`") {
          runEnd += 1;
        }
        const closePos = findNextBacktickRun(runsByLen, runEnd - i, runEnd);
        i = closePos !== -1 ? closePos + (runEnd - i) - 1 : runEnd - 1;
        continue;
      }
      if (ch === "(") {
        depth += 1;
      } else if (ch === ")") {
        depth -= 1;
        if (depth === 0) {
          closeIdx = i;
          break;
        }
      }
    }
    if (closeIdx === -1) {
      return null;
    }
    const inner = text.slice(openIdx + 1, closeIdx).trim();
    if (!inner || !/[A-Za-z0-9]/.test(inner)) {
      return null;
    }
    const trailing = text
      .slice(closeIdx + 1)
      .trim()
      .replace(/^[.;:\s]+/, "")
      .trim();

    let bullets = splitTopLevelClauses(inner, ";");
    if (bullets.length <= 1) {
      bullets = splitTopLevelClauses(inner, ".");
    }
    if (bullets.length === 0) {
      bullets = [inner];
    }

    if (trailing && /[A-Za-z0-9]/.test(trailing)) {
      let trailingClauses = splitTopLevelClauses(trailing, ";");
      if (trailingClauses.length <= 1) {
        trailingClauses = splitTopLevelClauses(trailing, ".");
      }
      if (trailingClauses.length > 0) {
        bullets = bullets.concat(trailingClauses);
      } else {
        bullets.push(trailing);
      }
    }

    return {
      verdict: match[1],
      bullets,
    };
  }

  function parseTelemetryNoteClauses(normalizedText) {
    const colonIdx = findFirstTopLevelColon(normalizedText);
    if (colonIdx !== -1) {
      let lead = normalizedText.slice(0, colonIdx).trim();
      let rest = normalizedText.slice(colonIdx + 1).trim();
      if (rest) {
        const unwrapped = unwrapVerdictParenthetical(rest);
        if (unwrapped) {
          lead = `${lead}: ${unwrapped.verdict}`;
          return { lead, bullets: unwrapped.bullets };
        }
        const verdictSentenceMatch = NOTE_VERDICT_SENTENCE_RE.exec(rest);
        if (verdictSentenceMatch) {
          const remaining = rest.slice(verdictSentenceMatch[0].length).trim();
          if (remaining) {
            lead = `${lead}: ${verdictSentenceMatch[1]}`;
            rest = remaining;
          }
        }
        let clauses = splitTopLevelClauses(rest, ";");
        if (clauses.length <= 1) {
          clauses = splitTopLevelClauses(rest, ".");
        }
        if (clauses.length >= 2) {
          const firstWord = clauses[0].replace(/\.$/, "");
          if (/^(?:PASS|FAIL|OK|ERROR|WARN)$/i.test(firstWord)) {
            lead = `${lead}: ${firstWord}`;
            return { lead, bullets: clauses.slice(1) };
          }
          return { lead, bullets: clauses };
        }
        if (clauses.length === 1) {
          return { lead, bullets: [clauses[0]] };
        }
      }
    }

    let clauses = splitTopLevelClauses(normalizedText, ";");
    if (clauses.length <= 1) {
      clauses = splitTopLevelClauses(normalizedText, ".");
    }
    if (clauses.length >= 2) {
      return { lead: clauses[0], bullets: clauses.slice(1) };
    }
    return { lead: clauses[0] || normalizedText, bullets: [] };
  }

  const RUN_NOTE_TOKEN_RE =
    /(?<![A-Za-z0-9_/-])TKT-\d+(?![A-Za-z0-9_/-])|(?<![A-Za-z0-9_./-])(?:\.agent-board\/)?(?:SPEC|DESIGN|DEV_HANDOFF|QA_REPORT|UI_GRADE)\.md(?![A-Za-z0-9_/-]|\.[A-Za-z0-9_])|(?<![=./_-])\b\d+\/\d+[ \t]+(?:pytest(?:[ \t]+tests?)?(?:[ \t]+(?:pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?))?|tests?(?:[ \t]+(?:pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?))?|pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?)\b|(?<![=./_-])\b\d+[ \t]+(?:pytest[ \t]+tests?(?:[ \t]+(?:pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?))?|pytest[ \t]+(?:fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?)|tests(?:[ \t]+(?:pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?))?|test[ \t]+(?:pass(?:ed|ing)?|fail(?:ed|ing|s)?|FAIL(?:ED|ING|S)?|Fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?))\b|(?<![#/_-])\b(?=[0-9a-f]{7}\b)(?=[0-9a-f]{0,6}[0-9])(?=[0-9a-f]{0,6}[a-f])[0-9a-f]{7}\b/g;
  const RUN_NOTE_TICKET_RE = /^TKT-\d+$/;
  const RUN_NOTE_SHA_RE = /^(?=[0-9a-f]{7}$)(?=[0-9a-f]{0,6}[0-9])(?=[0-9a-f]{0,6}[a-f])[0-9a-f]{7}$/;
  const RUN_NOTE_RATIO_PREFIX_RE = /^(\d+)\/(\d+)[ \t]+/;
  const RUN_NOTE_COUNT_PREFIX_RE = /^(\d+)[ \t]+/;
  const RUN_NOTE_NON_PASS_RE = /\b(?:fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?)\b/i;
  const BOARD_ARTIFACT_META = Object.assign(Object.create(null), {
    "SPEC.md": { filename: "SPEC.md", role: "boss", label: "Boss" },
    "DESIGN.md": { filename: "DESIGN.md", role: "ui-designer", label: "UI-Designer" },
    "DEV_HANDOFF.md": { filename: "DEV_HANDOFF.md", role: "dev", label: "Dev" },
    "QA_REPORT.md": { filename: "QA_REPORT.md", role: "qa", label: "QA" },
    "UI_GRADE.md": { filename: "UI_GRADE.md", role: "ui-grader", label: "UI-Grader" },
  });
  const BOARD_ARTIFACT_EXACT_RE =
    /^(?:\.agent-board\/)?(SPEC\.md|DESIGN\.md|DEV_HANDOFF\.md|QA_REPORT\.md|UI_GRADE\.md)$/;
  const INLINE_JUMP_TOKEN_RE =
    /(?<![A-Za-z0-9_./-])(?:\.agent-board\/)?(?:SPEC|DESIGN|DEV_HANDOFF|QA_REPORT|UI_GRADE)\.md(?![A-Za-z0-9_/-]|\.[A-Za-z0-9_])|(?<![A-Za-z0-9_/-])TKT-\d+(?![A-Za-z0-9_/-])/g;

  function resolveBoardArtifactTarget(tokenText) {
    const match = BOARD_ARTIFACT_EXACT_RE.exec(String(tokenText || "").trim());
    if (!match) {
      return null;
    }
    const meta = BOARD_ARTIFACT_META[match[1]];
    if (!meta) {
      return null;
    }
    const uiDesignerMissing =
      (typeof VALID_TABS !== "undefined" &&
        VALID_TABS &&
        typeof VALID_TABS.has === "function" &&
        !VALID_TABS.has("ui-designer")) ||
      (typeof els !== "undefined" &&
        els &&
        els.tabPanels &&
        !els.tabPanels["ui-designer"]);
    if (meta.role === "ui-designer" && uiDesignerMissing) {
      return { filename: meta.filename, role: "boss", label: "Boss" };
    }
    return meta;
  }

  function isValidBoardArtifactBoundary(text, startIdx, tokenLength) {
    const prevChar = startIdx > 0 ? text[startIdx - 1] : "";
    if (prevChar && /[A-Za-z0-9_./-]/.test(prevChar)) {
      return false;
    }
    const after = text.slice(startIdx + tokenLength);
    if (!after) {
      return true;
    }
    if (/^[A-Za-z0-9_/-]/.test(after) || /^\.[A-Za-z0-9_]/.test(after)) {
      return false;
    }
    return true;
  }

  function isStandaloneActivityTicket(text, startIdx, endIdx) {
    const prevChar = startIdx > 0 ? text[startIdx - 1] : "";
    const nextChar = endIdx < text.length ? text[endIdx] : "";
    if (prevChar === "/" || prevChar === "_" || prevChar === "-") {
      return false;
    }
    if (nextChar === "/" || nextChar === "_") {
      return false;
    }
    if (nextChar === "-" && endIdx + 1 < text.length && /[A-Za-z0-9]/.test(text[endIdx + 1])) {
      return false;
    }
    return true;
  }

  function createTicketJumpToken(tokenText, { extraClasses = "" } = {}) {
    const normalizedKey = String(tokenText || "").trim().toUpperCase();
    const classes = ["note-token", "note-token-ticket", "note-token-link"];
    if (extraClasses) {
      classes.push(extraClasses);
    }
    const btn = el("button", classes.join(" "), tokenText);
    btn.type = "button";
    const tooltipText = `Open ${normalizedKey} in Boss tab`;
    if (typeof btn.setAttribute === "function") {
      btn.setAttribute("data-ticket-key", normalizedKey);
    }
    if (typeof setCustomTooltip === "function") {
      setCustomTooltip(btn, tooltipText, tooltipText);
    } else if (typeof btn.setAttribute === "function") {
      btn.setAttribute("data-tooltip", tooltipText);
      btn.setAttribute("aria-label", tooltipText);
    }
    if (typeof btn.addEventListener === "function") {
      btn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") {
          event.stopPropagation();
        }
        if (typeof hideDarkTooltip === "function") {
          hideDarkTooltip();
        }
        if (typeof navigateToTicketKey === "function") {
          void navigateToTicketKey(normalizedKey);
        }
      });
    }
    return btn;
  }

  function createArtifactJumpToken(tokenText, { project = "" } = {}) {
    const target = resolveBoardArtifactTarget(tokenText);
    if (!target) {
      return el("code", "md-inline-code", tokenText);
    }
    const trimmedProject = typeof project === "string" ? project.trim() : "";
    const btn = el("button", "note-token note-token-artifact note-token-link", tokenText);
    btn.type = "button";
    const tooltipText = trimmedProject
      ? `Open ${target.filename} for ${trimmedProject} in ${target.label} tab`
      : `Open ${target.filename} in ${target.label} tab`;
    if (typeof btn.setAttribute === "function") {
      btn.setAttribute("data-artifact", target.filename);
      if (trimmedProject) {
        btn.setAttribute("data-project", trimmedProject);
      }
    }
    if (typeof setCustomTooltip === "function") {
      setCustomTooltip(btn, tooltipText, tooltipText);
    } else if (typeof btn.setAttribute === "function") {
      btn.setAttribute("data-tooltip", tooltipText);
      btn.setAttribute("aria-label", tooltipText);
    }
    if (typeof btn.addEventListener === "function") {
      btn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") {
          event.stopPropagation();
        }
        if (typeof hideDarkTooltip === "function") {
          hideDarkTooltip();
        }
        if (typeof navigateToBoardArtifact === "function") {
          navigateToBoardArtifact(target.filename, { project: trimmedProject });
        }
      });
    }
    return btn;
  }

  function appendBareJumpTokens(fragment, segment, options) {
    if (!segment) {
      return false;
    }
    const opts = options || {};
    INLINE_JUMP_TOKEN_RE.lastIndex = 0;
    let lastIdx = 0;
    let matchedAny = false;
    let match = INLINE_JUMP_TOKEN_RE.exec(segment);
    while (match !== null) {
      const startIdx = match.index;
      const tokenText = match[0];
      if (startIdx > lastIdx) {
        fragment.appendChild(document.createTextNode(segment.slice(lastIdx, startIdx)));
      }
      if (RUN_NOTE_TICKET_RE.test(tokenText)) {
        fragment.appendChild(createTicketJumpToken(tokenText));
        matchedAny = true;
      } else if (resolveBoardArtifactTarget(tokenText)) {
        fragment.appendChild(createArtifactJumpToken(tokenText, opts));
        matchedAny = true;
      } else {
        fragment.appendChild(document.createTextNode(tokenText));
      }
      lastIdx = startIdx + tokenText.length;
      match = INLINE_JUMP_TOKEN_RE.exec(segment);
    }
    if (lastIdx < segment.length) {
      fragment.appendChild(document.createTextNode(segment.slice(lastIdx)));
    }
    return matchedAny;
  }

  function buildInteractiveJumpFragment(text, options) {
    const str = String(text || "");
    if (
      !str ||
      typeof document === "undefined" ||
      !document ||
      typeof document.createDocumentFragment !== "function"
    ) {
      return null;
    }
    const opts = options || {};
    const fragment = document.createDocumentFragment();
    let matchedAny = false;

    if (str.includes("`") && typeof indexBacktickRuns === "function") {
      const runsByLen = indexBacktickRuns(str);
      let plainStart = 0;
      let i = 0;
      while (i < str.length) {
        if (str[i] === "`") {
          let runEnd = i + 1;
          while (runEnd < str.length && str[runEnd] === "`") {
            runEnd += 1;
          }
          const tickLen = runEnd - i;
          const closePos = findNextBacktickRun(runsByLen, tickLen, runEnd);
          if (closePos !== -1) {
            if (i > plainStart) {
              if (appendBareJumpTokens(fragment, str.slice(plainStart, i), opts)) {
                matchedAny = true;
              }
            }
            let codeText = str.slice(runEnd, closePos);
            if (
              codeText.length >= 2 &&
              codeText.startsWith(" ") &&
              codeText.endsWith(" ") &&
              codeText.trim().length > 0
            ) {
              codeText = codeText.slice(1, -1);
            }
            const trimmedCode = codeText.trim();
            if (RUN_NOTE_TICKET_RE.test(trimmedCode)) {
              fragment.appendChild(createTicketJumpToken(trimmedCode));
              matchedAny = true;
            } else if (resolveBoardArtifactTarget(trimmedCode)) {
              fragment.appendChild(createArtifactJumpToken(trimmedCode, opts));
              matchedAny = true;
            } else {
              fragment.appendChild(document.createTextNode(str.slice(i, closePos + tickLen)));
            }
            i = closePos + tickLen;
            plainStart = i;
            continue;
          }
          i = runEnd;
          continue;
        }
        i += 1;
      }
      if (plainStart < str.length) {
        if (appendBareJumpTokens(fragment, str.slice(plainStart), opts)) {
          matchedAny = true;
        }
      }
      return matchedAny ? fragment : null;
    }

    matchedAny = appendBareJumpTokens(fragment, str, opts);
    return matchedAny ? fragment : null;
  }

  function classifyRunNoteToken(token) {
    if (!token) {
      return "";
    }
    if (RUN_NOTE_TICKET_RE.test(token)) {
      return "note-token note-token-ticket";
    }
    if (resolveBoardArtifactTarget(token)) {
      return "note-token note-token-artifact";
    }
    if (RUN_NOTE_SHA_RE.test(token)) {
      return "note-token note-token-sha";
    }
    const hasNonPassOutcome = RUN_NOTE_NON_PASS_RE.test(token);
    const ratioMatch = RUN_NOTE_RATIO_PREFIX_RE.exec(token);
    if (ratioMatch) {
      if (hasNonPassOutcome) {
        return "note-token note-token-tests-partial";
      }
      const normPassed = ratioMatch[1].replace(/^0+/, "") || "0";
      const normTotal = ratioMatch[2].replace(/^0+/, "") || "0";
      return normTotal !== "0" && normPassed === normTotal
        ? "note-token note-token-tests"
        : "note-token note-token-tests-partial";
    }
    const countMatch = RUN_NOTE_COUNT_PREFIX_RE.exec(token);
    if (countMatch) {
      if (hasNonPassOutcome) {
        return "note-token note-token-tests-partial";
      }
      const normCount = countMatch[1].replace(/^0+/, "") || "0";
      return normCount !== "0"
        ? "note-token note-token-tests"
        : "note-token note-token-tests-partial";
    }
    return "";
  }

  function appendRunNoteTokens(fragment, segment, options) {
    if (!segment) {
      return;
    }
    const opts = options || {};
    RUN_NOTE_TOKEN_RE.lastIndex = 0;
    let lastIdx = 0;
    let match = RUN_NOTE_TOKEN_RE.exec(segment);
    while (match !== null) {
      const startIdx = match.index;
      const tokenText = match[0];
      if (startIdx > lastIdx) {
        fragment.appendChild(document.createTextNode(segment.slice(lastIdx, startIdx)));
      }
      const tokenClass = classifyRunNoteToken(tokenText);
      if (tokenClass === "note-token note-token-ticket") {
        fragment.appendChild(createTicketJumpToken(tokenText));
      } else if (tokenClass === "note-token note-token-artifact") {
        fragment.appendChild(createArtifactJumpToken(tokenText, opts));
      } else if (tokenClass) {
        fragment.appendChild(el("code", tokenClass, tokenText));
      } else {
        fragment.appendChild(document.createTextNode(tokenText));
      }
      lastIdx = startIdx + tokenText.length;
      match = RUN_NOTE_TOKEN_RE.exec(segment);
    }
    if (lastIdx < segment.length) {
      fragment.appendChild(document.createTextNode(segment.slice(lastIdx)));
    }
  }

  function renderRunNoteTokens(text, options) {
    const fragment = document.createDocumentFragment();
    if (text === null || text === undefined || text === "") {
      return fragment;
    }
    const str = String(text);
    const opts = options || {};
    if (str.includes("`") && typeof indexBacktickRuns === "function") {
      const runsByLen = indexBacktickRuns(str);
      let plainStart = 0;
      let i = 0;
      while (i < str.length) {
        if (str[i] === "`") {
          let runEnd = i + 1;
          while (runEnd < str.length && str[runEnd] === "`") {
            runEnd += 1;
          }
          const tickLen = runEnd - i;
          const closePos = findNextBacktickRun(runsByLen, tickLen, runEnd);
          if (closePos !== -1) {
            if (i > plainStart) {
              appendRunNoteTokens(fragment, str.slice(plainStart, i), opts);
            }
            let codeText = str.slice(runEnd, closePos);
            if (
              codeText.length >= 2 &&
              codeText.startsWith(" ") &&
              codeText.endsWith(" ") &&
              codeText.trim().length > 0
            ) {
              codeText = codeText.slice(1, -1);
            }
            const trimmedCode = codeText.trim();
            if (RUN_NOTE_TICKET_RE.test(trimmedCode)) {
              fragment.appendChild(createTicketJumpToken(trimmedCode));
            } else if (resolveBoardArtifactTarget(trimmedCode)) {
              fragment.appendChild(createArtifactJumpToken(trimmedCode, opts));
            } else {
              fragment.appendChild(document.createTextNode(str.slice(i, closePos + tickLen)));
            }
            i = closePos + tickLen;
            plainStart = i;
            continue;
          }
          i = runEnd;
          continue;
        }
        i += 1;
      }
      if (plainStart < str.length) {
        appendRunNoteTokens(fragment, str.slice(plainStart), opts);
      }
      return fragment;
    }
    appendRunNoteTokens(fragment, str, opts);
    return fragment;
  }

  function appendTechnicalTokenChips(fragment, plainSegment, options) {
    if (!plainSegment) {
      return;
    }
    const opts = options || {};
    NOTE_TECH_TOKEN_RE.lastIndex = 0;
    let lastIdx = 0;
    let match = NOTE_TECH_TOKEN_RE.exec(plainSegment);
    while (match !== null) {
      const startIdx = match.index;
      const rawMatch = match[0];
      if (startIdx > lastIdx) {
        appendRunNoteTokens(fragment, plainSegment.slice(lastIdx, startIdx), opts);
      }
      let tokenText = rawMatch;
      let trailingDots = "";
      while (tokenText.endsWith(".")) {
        trailingDots += ".";
        tokenText = tokenText.slice(0, -1);
      }
      if (tokenText) {
        const prevChar = startIdx > 0 ? plainSegment[startIdx - 1] : "";
        const tokenClass = classifyRunNoteToken(tokenText);
        const isBlockedSha =
          tokenClass === "note-token note-token-sha" &&
          (prevChar === "#" || prevChar === "/" || prevChar === "-" || prevChar === "_");
        if (isBlockedSha) {
          fragment.appendChild(document.createTextNode(tokenText));
        } else if (tokenClass === "note-token note-token-ticket") {
          if (isStandaloneActivityTicket(plainSegment, startIdx, startIdx + tokenText.length)) {
            fragment.appendChild(createTicketJumpToken(tokenText));
          } else {
            fragment.appendChild(document.createTextNode(tokenText));
          }
        } else if (tokenClass === "note-token note-token-artifact") {
          if (isValidBoardArtifactBoundary(plainSegment, startIdx, tokenText.length)) {
            fragment.appendChild(createArtifactJumpToken(tokenText, opts));
          } else {
            fragment.appendChild(document.createTextNode(tokenText));
          }
        } else if (tokenClass) {
          fragment.appendChild(el("code", tokenClass, tokenText));
        } else {
          fragment.appendChild(el("code", "md-inline-code", tokenText));
        }
      }
      if (trailingDots) {
        fragment.appendChild(document.createTextNode(trailingDots));
      }
      lastIdx = startIdx + rawMatch.length;
      match = NOTE_TECH_TOKEN_RE.exec(plainSegment);
    }
    if (lastIdx < plainSegment.length) {
      appendRunNoteTokens(fragment, plainSegment.slice(lastIdx), opts);
    }
  }

  function renderStructuredInlineTokens(text, options) {
    const fragment = document.createDocumentFragment();
    if (!text) {
      return fragment;
    }
    const opts = options || {};
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    let plainStart = 0;
    let i = 0;

    while (i < text.length) {
      if (text[i] === "`") {
        let runEnd = i + 1;
        while (runEnd < text.length && text[runEnd] === "`") {
          runEnd += 1;
        }
        const tickLen = runEnd - i;
        const closePos = findNextBacktickRun(runsByLen, tickLen, runEnd);
        if (closePos !== -1) {
          if (i > plainStart) {
            appendTechnicalTokenChips(fragment, text.slice(plainStart, i), opts);
          }
          let codeText = text.slice(runEnd, closePos);
          if (
            codeText.length >= 2 &&
            codeText.startsWith(" ") &&
            codeText.endsWith(" ") &&
            codeText.trim().length > 0
          ) {
            codeText = codeText.slice(1, -1);
          }
          const trimmedCode = codeText.trim();
          if (RUN_NOTE_TICKET_RE.test(trimmedCode)) {
            fragment.appendChild(createTicketJumpToken(trimmedCode));
          } else if (resolveBoardArtifactTarget(trimmedCode)) {
            fragment.appendChild(createArtifactJumpToken(trimmedCode, opts));
          } else {
            fragment.appendChild(el("code", "md-inline-code", codeText));
          }
          i = closePos + tickLen;
          plainStart = i;
          continue;
        }
        i = runEnd;
        continue;
      }
      i += 1;
    }

    if (plainStart < text.length) {
      appendTechnicalTokenChips(fragment, text.slice(plainStart), opts);
    }
    return fragment;
  }

  function populateStructuredTelemetryNote(container, normalizedText, options) {
    const opts = options || {};
    clearNode(container);
    container.classList.remove("md-prose");
    if (hasMultilineMarkdownStructure(normalizedText)) {
      container.classList.add("md-prose");
      container.appendChild(renderMarkdownToFragment(normalizedText, ""));
      if (typeof highlightDialogueTechnicalTokensInElement === "function") {
        highlightDialogueTechnicalTokensInElement(container, "", opts);
      }
      return;
    }
    const { lead, bullets } = parseTelemetryNoteClauses(normalizedText);
    const leadEl = el("p", "note-structured-lead");
    leadEl.appendChild(renderStructuredInlineTokens(lead, opts));
    container.appendChild(leadEl);

    if (bullets.length > 0) {
      const listEl = el("ul", "note-structured-list");
      for (const bullet of bullets) {
        const li = el("li");
        li.appendChild(renderStructuredInlineTokens(bullet, opts));
        listEl.appendChild(li);
      }
      container.appendChild(listEl);
    }
  }

  const ACTIVITY_WRAPPER_FILLER_WORDS = new Set([
    "base",
    "main",
    "commit",
    "vs",
    "from",
    "on",
    "at",
    "ref",
    "sha",
    "head",
    "merged",
    "branch",
    "ticket",
  ]);
  const ACTIVITY_WRAPPER_SEP_CHARS = new Set([
    " ",
    "\t",
    "+",
    ",",
    ";",
    "&",
    "|",
    "·",
    ":",
    "/",
    "-",
    "–",
    "—",
    ">",
    "→",
  ]);
  const ACTIVITY_MEANINGFUL_CHAR_RE = /[\p{L}\p{N}\p{Extended_Pictographic}]/u;

  function isActivityWordChar(ch) {
    const code = ch.charCodeAt(0);
    return (
      (code >= 48 && code <= 57) ||
      (code >= 65 && code <= 90) ||
      (code >= 97 && code <= 122) ||
      code === 95
    );
  }

  function stripExtractedBackticks(text, marker) {
    if (!text.includes("`") || !text.includes(marker)) {
      return text;
    }
    let out = "";
    let i = 0;
    while (i < text.length) {
      if (text[i] === "`") {
        const closeIdx = text.indexOf("`", i + 1);
        if (closeIdx !== -1) {
          const inner = text.slice(i + 1, closeIdx);
          if (inner.includes(marker)) {
            const rest = inner.split(marker).join("").trim();
            let sepOnly = true;
            for (let k = 0; k < rest.length; k += 1) {
              if (!ACTIVITY_WRAPPER_SEP_CHARS.has(rest[k])) {
                sepOnly = false;
                break;
              }
            }
            if (!rest || sepOnly) {
              out += marker;
              i = closeIdx + 1;
              continue;
            }
          }
          out += text.slice(i, closeIdx + 1);
          i = closeIdx + 1;
          continue;
        }
      }
      out += text[i];
      i += 1;
    }
    return out;
  }

  function stripExtractedWrappers(text, marker) {
    if (!text.includes(marker)) {
      return text;
    }
    const src = stripExtractedBackticks(text, marker);
    const out = [];
    const stack = [];
    const mLen = marker.length;
    let i = 0;

    while (i < src.length) {
      if (src.startsWith(marker, i)) {
        out.push(marker);
        if (stack.length > 0) {
          stack[stack.length - 1].hasMarker = true;
        }
        i += mLen;
        continue;
      }

      const ch = src[i];
      if (ch === "(" || ch === "[") {
        stack.push({
          closeCh: ch === "(" ? ")" : "]",
          outStart: out.length,
          hasMarker: false,
          hasNonFiller: false,
        });
        out.push(ch);
        i += 1;
        continue;
      }

      if (
        (ch === ")" || ch === "]") &&
        stack.length > 0 &&
        stack[stack.length - 1].closeCh === ch
      ) {
        const frame = stack.pop();
        if (frame.hasMarker && !frame.hasNonFiller) {
          out.length = frame.outStart;
          out.push(marker);
          if (stack.length > 0) {
            stack[stack.length - 1].hasMarker = true;
          }
        } else {
          out.push(ch);
          if (stack.length > 0) {
            if (frame.hasMarker) {
              stack[stack.length - 1].hasMarker = true;
            }
            stack[stack.length - 1].hasNonFiller = true;
          }
        }
        i += 1;
        continue;
      }

      if (isActivityWordChar(ch)) {
        let j = i + 1;
        while (j < src.length && isActivityWordChar(src[j])) {
          j += 1;
        }
        const word = src.slice(i, j);
        out.push(word);
        if (stack.length > 0 && !ACTIVITY_WRAPPER_FILLER_WORDS.has(word.toLowerCase())) {
          stack[stack.length - 1].hasNonFiller = true;
        }
        i = j;
        continue;
      }

      out.push(ch);
      if (stack.length > 0 && !ACTIVITY_WRAPPER_SEP_CHARS.has(ch)) {
        stack[stack.length - 1].hasNonFiller = true;
      }
      i += 1;
    }

    return out.join("");
  }

  function escapeActivityRegExp(str) {
    return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function cleanExtractedActivitySummary(marked, marker) {
    let s = stripExtractedWrappers(marked, marker);
    const m = escapeActivityRegExp(marker);

    const adjacentMarkerRe = new RegExp(`${m}[ \\t+,&/|·>→\\-]*${m}`, "g");
    const openFillerSepRe = new RegExp(
      `([(\\[])[ \\t]*(?:base|commit|sha|ref)[ \\t]+${m}[ \\t,;:+&\\-–—/|·]+`,
      "gi"
    );
    const openSepRe = new RegExp(`([(\\[])[ \\t]*${m}[ \\t,;:+&\\-–—/|·]+`, "g");
    const closeSepRe = new RegExp(`[ \\t,;+&\\-–—/|·]+${m}[ \\t]*([)\\]])`, "g");
    const clauseSepAfterRe = new RegExp(`([:;])[ \\t]*${m}[ \\t,;+&/|·]+`, "g");
    const commaMarkerCommaRe = new RegExp(`([,;])[ \\t]*${m}[ \\t]*\\1`, "g");
    const commaMarkerSemiRe = new RegExp(`,[ \\t]*${m}[ \\t]*;`, "g");
    const semiMarkerCommaRe = new RegExp(`;[ \\t]*${m}[ \\t]*,`, "g");
    const conjBeforeEndRe = new RegExp(
      `[ \\t]*[+&][ \\t]*${m}(?=[ \\t]*(?:[.;,)?!\\]]|$))`,
      "g"
    );
    const trailingSepBeforeDotRe = new RegExp(
      `[ \\t]*[,;:+&\\-–—][ \\t]*${m}(?=[ \\t]*\\.(?:$|[\\s)\\]]))`,
      "g"
    );
    const danglingPrepRe = new RegExp(
      `(^|[ \\t(\\[])(?:of|for|on|at|from)[ \\t]+${m}(?=[ \\t]*(?:[:;,.)\\]—–]|\\n|$|(?:\\b(?:on|in|at|for|of|with|from|to)\\b)))`,
      "gi"
    );
    const leadingMarkerRe = new RegExp(
      `^[ \\t]*${m}[ \\t:;,+&|·/—–>→]*(?:-(?=[ \\t]|$))?[ \\t]*`,
      "g"
    );
    const trailingMarkerRe = new RegExp(`[ \\t:;,+&|·/—–>→]*${m}[ \\t]*$`, "g");

    for (let pass = 0; pass < 4; pass += 1) {
      const prev = s;
      s = stripExtractedWrappers(s, marker);
      s = s.replace(adjacentMarkerRe, marker);
      s = s.replace(openFillerSepRe, "$1");
      s = s.replace(openSepRe, "$1");
      s = s.replace(closeSepRe, "$1");
      s = s.replace(clauseSepAfterRe, "$1 ");
      s = s.replace(commaMarkerCommaRe, "$1");
      s = s.replace(commaMarkerSemiRe, ";");
      s = s.replace(semiMarkerCommaRe, ";");
      s = s.replace(conjBeforeEndRe, marker);
      s = s.replace(trailingSepBeforeDotRe, marker);
      s = s.replace(danglingPrepRe, `$1${marker}`);
      s = s.replace(leadingMarkerRe, "");
      s = s.replace(trailingMarkerRe, "");
      if (s === prev) {
        break;
      }
    }

    s = s.split(marker).join(" ");
    const cleanedLines = [];
    const rawLines = s.split("\n");
    for (let i = 0; i < rawLines.length; i += 1) {
      let line = rawLines[i]
        .replace(/[ \t]{2,}/g, " ")
        .replace(/[ \t]+([,;:])/g, "$1")
        .replace(/[ \t]+(\.(?=$|[\s)\]]))/g, "$1")
        .replace(/([(\[])[ \t]+/g, "$1")
        .replace(/[ \t]+([)\]])/g, "$1")
        .replace(/([:;])[ \t]*[,;]+/g, "$1")
        .replace(/,[ \t]*,/g, ",")
        .replace(/;[ \t]*;/g, ";")
        .trim();
      line = line.replace(/^(?:[:;,+&|·—–]|->|→|-(?=\s|$))+\s*/, "");
      line = line.replace(/\s*(?:[:;,+&|·—–]|->|→|(?<=\s)-)+$/, "");
      line = line.trim();
      if (line && ACTIVITY_MEANINGFUL_CHAR_RE.test(line)) {
        cleanedLines.push(line);
      }
    }

    return cleanedLines.join("\n").trim();
  }

  function parseActivityNoteParts(rawText) {
    const text = rawText === null || rawText === undefined ? "" : String(rawText);
    if (!text.trim()) {
      return { leadTicket: null, summary: "", shas: [], tests: [] };
    }
    let marker = "\uE000";
    while (text.includes(marker)) {
      marker += "0";
    }

    let leadTicket = null;
    const shas = [];
    const seenShas = new Set();
    const tests = [];
    const seenTests = new Set();

    RUN_NOTE_TOKEN_RE.lastIndex = 0;
    let lastIdx = 0;
    let marked = "";
    let match = RUN_NOTE_TOKEN_RE.exec(text);
    while (match !== null) {
      const startIdx = match.index;
      const tokenText = match[0];
      const endIdx = startIdx + tokenText.length;
      const tokenClass = classifyRunNoteToken(tokenText);

      if (startIdx > lastIdx) {
        marked += text.slice(lastIdx, startIdx);
      }

      let extracted = false;
      if (tokenClass === "note-token note-token-ticket") {
        if (isStandaloneActivityTicket(text, startIdx, endIdx)) {
          if (leadTicket === null) {
            leadTicket = tokenText;
            extracted = true;
          } else if (leadTicket === tokenText) {
            extracted = true;
          }
        }
      } else if (tokenClass === "note-token note-token-sha") {
        if (!seenShas.has(tokenText)) {
          seenShas.add(tokenText);
          shas.push(tokenText);
        }
        extracted = true;
      } else if (
        tokenClass === "note-token note-token-tests" ||
        tokenClass === "note-token note-token-tests-partial"
      ) {
        if (!seenTests.has(tokenText)) {
          seenTests.add(tokenText);
          tests.push({ text: tokenText, cls: tokenClass });
        }
        extracted = true;
      }

      marked += extracted ? marker : tokenText;
      lastIdx = endIdx;
      match = RUN_NOTE_TOKEN_RE.exec(text);
    }

    if (lastIdx < text.length) {
      marked += text.slice(lastIdx);
    }

    const summary = cleanExtractedActivitySummary(marked, marker);
    return { leadTicket, summary, shas, tests };
  }

  function buildActivityNoteRow(
    normalizedText,
    { textClass = "note-text", clampClass = "", isExpanded = false, project = "" } = {}
  ) {
    const parts = parseActivityNoteParts(normalizedText);
    const hasMeta = parts.shas.length > 0 || parts.tests.length > 0;
    let summaryText = parts.summary;
    if (!parts.leadTicket && !summaryText && !hasMeta) {
      summaryText = normalizedText;
    }
    const hasMain = Boolean(parts.leadTicket || summaryText);

    const rowClasses = ["note-activity-row"];
    if (!hasMain && hasMeta) {
      rowClasses.push("is-meta-only");
    }
    if (isExpanded) {
      rowClasses.push("hidden");
    }
    const rowEl = el("div", rowClasses.join(" "));
    let proseEl = null;

    if (hasMain) {
      const mainEl = el("div", "note-activity-main");
      const proseClasses = [textClass, "note-activity-prose"];
      if (clampClass && !isExpanded) {
        proseClasses.push(clampClass);
      }
      if (isExpanded) {
        proseClasses.push("hidden");
      }
      proseEl = el("p", proseClasses.join(" "));
      if (parts.leadTicket) {
        proseEl.appendChild(
          createTicketJumpToken(parts.leadTicket, { extraClasses: "note-lead-ticket" })
        );
      }
      if (summaryText) {
        const jumpFrag = buildInteractiveJumpFragment(summaryText, { project });
        if (jumpFrag) {
          const summarySpan = el("span", "note-summary-text");
          summarySpan.appendChild(jumpFrag);
          proseEl.appendChild(summarySpan);
        } else {
          proseEl.appendChild(el("span", "note-summary-text", summaryText));
        }
      }
      mainEl.appendChild(proseEl);
      rowEl.appendChild(mainEl);
    } else if (clampClass && !isExpanded) {
      rowEl.classList.add(clampClass);
    }

    if (hasMeta) {
      const metaEl = el("div", "note-activity-meta");
      for (let i = 0; i < parts.shas.length; i += 1) {
        metaEl.appendChild(el("code", "note-token note-token-sha", parts.shas[i]));
      }
      for (let i = 0; i < parts.tests.length; i += 1) {
        metaEl.appendChild(el("code", parts.tests[i].cls, parts.tests[i].text));
      }
      rowEl.appendChild(metaEl);
    }

    return { rowEl, proseEl };
  }

  function createClampableNote({
    text,
    fallback = "—",
    clampLines = NOTE_CLAMP_2_LINES,
    maxChars = NOTE_CLAMP_2_CHARS,
    key = "",
    textClass = "note-text",
    noteIdPrefix = "note",
    activityRow = false,
    project = "",
  }) {
    const normalized = normalizeClampText(text);
    const wrap = el("div", "clampable-block");
    if (!normalized) {
      wrap.appendChild(el("p", `${textClass} is-fallback`, fallback));
      return wrap;
    }

    const tokenOptions = { project };
    const needsClamp = shouldClampText(normalized, maxChars, clampLines);
    if (needsClamp) {
      const clampClass = `is-clamped-${clampLines}`;
      const isExpanded = Boolean(key && state.expandedNotes.has(key));
      clampDomSeq += 1;
      const noteId = `${noteIdPrefix}-${shortHash(key || normalized)}-${clampDomSeq}`;

      const contentRegion = el("div", "note-content-region");
      contentRegion.id = noteId;

      let collapsedEl = null;
      let textEl = null;
      if (activityRow) {
        const built = buildActivityNoteRow(normalized, {
          textClass,
          clampClass,
          isExpanded,
          project,
        });
        collapsedEl = built.rowEl;
        textEl = built.proseEl || built.rowEl;
      } else {
        textEl = el(
          "p",
          isExpanded ? `${textClass} hidden` : `${textClass} ${clampClass}`
        );
        textEl.appendChild(renderRunNoteTokens(normalized, tokenOptions));
        collapsedEl = textEl;
      }

      const structuredEl = el("div", isExpanded ? "note-structured" : "note-structured hidden");
      let structuredBuilt = false;
      const ensureStructuredBuilt = () => {
        if (!structuredBuilt) {
          populateStructuredTelemetryNote(structuredEl, normalized, tokenOptions);
          structuredBuilt = true;
        }
      };
      if (isExpanded) {
        ensureStructuredBuilt();
      }

      contentRegion.appendChild(collapsedEl);
      contentRegion.appendChild(structuredEl);
      wrap.appendChild(contentRegion);

      const toggleBtn = el("button", "btn-text-toggle", isExpanded ? "Show less" : "Show more");
      toggleBtn.type = "button";
      toggleBtn.setAttribute("aria-expanded", String(isExpanded));
      toggleBtn.setAttribute("aria-controls", noteId);
      toggleBtn.addEventListener("click", () => {
        const currentlyExpanded = !textEl.classList.contains(clampClass);
        const nextExpanded = !currentlyExpanded;
        if (key) {
          setNoteExpanded(key, nextExpanded);
        }
        textEl.classList.toggle(clampClass, !nextExpanded);
        collapsedEl.classList.toggle("hidden", nextExpanded);
        if (collapsedEl !== textEl) {
          textEl.classList.toggle("hidden", nextExpanded);
        }
        if (nextExpanded) {
          ensureStructuredBuilt();
        }
        structuredEl.classList.toggle("hidden", !nextExpanded);
        toggleBtn.textContent = nextExpanded ? "Show less" : "Show more";
        toggleBtn.setAttribute("aria-expanded", String(nextExpanded));
      });
      wrap.appendChild(toggleBtn);
    } else if (activityRow) {
      const built = buildActivityNoteRow(normalized, {
        textClass,
        clampClass: "",
        isExpanded: false,
        project,
      });
      wrap.appendChild(built.rowEl);
    } else {
      const textEl = el("p", textClass);
      textEl.appendChild(renderRunNoteTokens(normalized, tokenOptions));
      wrap.appendChild(textEl);
    }

    return wrap;
  }

  function shouldClampMarkdown(rawText, maxChars, maxLines) {
    const normalized = normalizeClampText(rawText);
    if (!normalized) {
      return false;
    }
    if (shouldClampText(normalized, maxChars, maxLines)) {
      return true;
    }
    const lines = normalized.split("\n");
    let listItems = 0;
    let blockCount = 0;
    let inNonEmptyBlock = false;
    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];
      if (!line.trim()) {
        inNonEmptyBlock = false;
        continue;
      }
      if (!inNonEmptyBlock) {
        blockCount += 1;
        inNonEmptyBlock = true;
      }
      if (MD_FENCE_OPEN_RE.test(line) || isMarkdownTableStart(lines, i)) {
        return true;
      }
      if (parseMarkdownListItem(line) !== null) {
        listItems += 1;
        if (listItems >= 3) {
          return true;
        }
      }
    }
    return blockCount >= 3 || (blockCount >= 2 && normalized.length > Math.floor(maxChars * 0.65));
  }

  function applyClampToMarkdownElement(
    bodyEl,
    toggleContainer,
    {
      text,
      fallback = "—",
      clampClass = "md-clamped-desc",
      maxLines = DESC_CLAMP_3_LINES,
      maxChars = DESC_CLAMP_3_CHARS,
      key = "",
    }
  ) {
    if (!bodyEl) {
      return;
    }
    const normalized = normalizeClampText(text);
    const needsClamp = normalized ? shouldClampMarkdown(normalized, maxChars, maxLines) : false;
    const isExpanded = Boolean(
      needsClamp && key && state.expandedNotes && state.expandedNotes.has(key)
    );
    const makeFingerprint = (expandedFlag) =>
      [
        key || "",
        normalized,
        fallback || "",
        clampClass || "",
        String(maxLines),
        String(maxChars),
        needsClamp ? (expandedFlag ? "1" : "0") : "n",
      ].join("\u0000");
    const nextFingerprint = makeFingerprint(isExpanded);
    const prevFingerprint =
      typeof bodyEl.getAttribute === "function"
        ? bodyEl.getAttribute("data-render-fingerprint")
        : null;
    const hasRenderedChildren = Boolean(
      (bodyEl.childNodes && bodyEl.childNodes.length > 0) ||
        (bodyEl.children && bodyEl.children.length > 0)
    );
    if (prevFingerprint === nextFingerprint && hasRenderedChildren) {
      return;
    }

    const swapChildren =
      typeof replaceNodeChildren === "function"
        ? replaceNodeChildren
        : (target, ...nodes) => {
            if (!target) {
              return;
            }
            if (typeof target.replaceChildren === "function") {
              target.replaceChildren(...nodes);
            } else {
              if (target === bodyEl) {
                clearNode(bodyEl);
              } else if (target === toggleContainer) {
                clearNode(toggleContainer);
              } else {
                clearNode(target);
              }
              for (const child of nodes) {
                if (child !== null && child !== undefined) {
                  target.appendChild(child);
                }
              }
            }
          };

    bodyEl.classList.remove(
      "md-clamped-desc",
      "md-clamped-msg",
      "is-clamped-1",
      "is-clamped-2",
      "is-clamped-3",
      "is-clamped-4"
    );
    bodyEl.classList.add("md-prose");

    if (!normalized) {
      if (typeof bodyEl.replaceChildren === "function") {
        swapChildren(bodyEl, el("p", "md-empty", fallback));
      } else {
        clearNode(bodyEl);
        bodyEl.appendChild(el("p", "md-empty", fallback));
      }
      if (toggleContainer) {
        swapChildren(toggleContainer);
      }
      if (typeof bodyEl.setAttribute === "function") {
        bodyEl.setAttribute("data-render-fingerprint", nextFingerprint);
      }
      return;
    }

    bodyEl.classList.add("md-prose");
    swapChildren(bodyEl, renderMarkdownToFragment(normalized, fallback));
    if (typeof bodyEl.setAttribute === "function") {
      bodyEl.setAttribute("data-render-fingerprint", nextFingerprint);
    }
    if (!needsClamp) {
      if (toggleContainer) {
        swapChildren(toggleContainer);
      }
      return;
    }

    bodyEl.classList.toggle(clampClass, !isExpanded);

    if (toggleContainer) {
      const toggleBtn = el("button", "btn-text-toggle", isExpanded ? "Show less" : "Show more");
      toggleBtn.type = "button";
      toggleBtn.setAttribute("aria-expanded", String(isExpanded));
      if (bodyEl.id) {
        toggleBtn.setAttribute("aria-controls", bodyEl.id);
      }
      toggleBtn.addEventListener("click", () => {
        const currentlyExpanded = !bodyEl.classList.contains(clampClass);
        const nextExpanded = !currentlyExpanded;
        if (key) {
          setNoteExpanded(key, nextExpanded);
        }
        bodyEl.classList.toggle(clampClass, !nextExpanded);
        toggleBtn.textContent = nextExpanded ? "Show less" : "Show more";
        toggleBtn.setAttribute("aria-expanded", String(nextExpanded));
        if (typeof bodyEl.setAttribute === "function") {
          bodyEl.setAttribute("data-render-fingerprint", makeFingerprint(nextExpanded));
        }
      });
      swapChildren(toggleContainer, toggleBtn);
    }
  }

  const LEGACY_DIALOGUE_MIN_CHARS = 220;
  const LEGACY_SENTENCE_ABBREV_RE =
    /(?:^|[\s(/])(?:e\.g|i\.e|vs|etc|fig|no|dr|mr|mrs|ms|prof|sr|jr|st|dept|est|approx|misc|inc|ltd|corp|v\d+(?:\.\d+)*)$/i;
  const LEGACY_URL_SCHEME_BEFORE_COLON_RE = /(?:^|[\s(\[])(?:https?|ftp|file|mailto)$/i;

  const DIALOGUE_BARE_TOKEN_RE =
    /(?<![A-Za-z0-9_./-])(?:feat|fix|task|chore)\/[A-Za-z0-9_.-]+|(?<![A-Za-z0-9_./-])(?:\.agent-board|src|tests)\/[A-Za-z0-9_./-]+|(?<![A-Za-z0-9_./-])(?:SPEC|DESIGN|DEV_HANDOFF|QA_REPORT|UI_GRADE)\.md(?![A-Za-z0-9_/-]|\.[A-Za-z0-9_])|(?<![A-Za-z0-9_-])--[a-z][a-z0-9-]*[a-z0-9](?![A-Za-z0-9_-])|(?<![A-Za-z0-9_/-])TKT-\d+(?![A-Za-z0-9_-])|(?<![.#/_A-Za-z0-9-])(?=[0-9a-f]{7}(?!\.\w|[A-Za-z0-9_-]))(?=[0-9a-f]{0,6}[0-9])(?=[0-9a-f]{0,6}[a-f])[0-9a-f]{7}|(?<![A-Za-z0-9_./-])\d+\/\d+(?!\.\w|[A-Za-z0-9_/-])/g;
  const DIALOGUE_BRANCH_RE = /^(?:feat|fix|task|chore)\/[A-Za-z0-9_.-]+$/;
  const DIALOGUE_PATH_RE = /^(?:\.agent-board|src|tests)\/[A-Za-z0-9_./-]+$/;
  const DIALOGUE_CSS_VAR_RE = /^--[a-z][a-z0-9-]*[a-z0-9]$/;
  const DIALOGUE_RATIO_RE = /^(\d+)\/(\d+)$/;
  const DIALOGUE_RATIO_NON_PASS_AFTER_RE =
    /^(?:[ \t)\]}>:,;–—-]*)(?:(?:baseline|pytest|unit|integration|e2e|tests?|checks?|cases?|runs?|specs?)[ \t]+){0,2}(?:fail(?:ed|ing|s)?|error(?:ed|s)?|skip(?:ped|ping)?)\b/i;
  const DIALOGUE_TRAILING_PUNCT_RE = /[.,;:)\]]+$/;
  const DIALOGUE_TOKEN_SKIP_TAGS = new Set(["CODE", "PRE", "A", "BUTTON"]);
  const DIALOGUE_TOKEN_BLOCK_TAGS = new Set([
    "P",
    "LI",
    "DIV",
    "BLOCKQUOTE",
    "H1",
    "H2",
    "H3",
    "H4",
    "H5",
    "H6",
    "TD",
    "TH",
    "TR",
    "TABLE",
    "THEAD",
    "TBODY",
    "UL",
    "OL",
    "PRE",
    "HR",
    "BR",
    "SECTION",
    "ARTICLE",
  ]);
  const DIALOGUE_TRAILING_CONTEXT_MAX_CHARS = 80;

  function advanceBalancedBacktick(text, index, runsByLen) {
    let runEnd = index + 1;
    while (runEnd < text.length && text[runEnd] === "`") {
      runEnd += 1;
    }
    const closePos = findNextBacktickRun(runsByLen, runEnd - index, runEnd);
    return closePos !== -1 ? closePos + (runEnd - index) - 1 : runEnd - 1;
  }

  function isLegacyDialogueBrick(rawText) {
    const normalized = normalizeClampText(rawText);
    if (!normalized || normalized.length <= LEGACY_DIALOGUE_MIN_CHARS) {
      return false;
    }
    if (/\n[ \t]*\n/.test(normalized)) {
      return false;
    }
    const lines = normalized.split("\n");
    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];
      if (
        MD_HEADING_RE.test(line) ||
        parseMarkdownListItem(line) !== null ||
        MD_FENCE_OPEN_RE.test(line) ||
        MD_BLOCKQUOTE_RE.test(line) ||
        MD_HR_RE.test(line) ||
        isMarkdownTableStart(lines, i)
      ) {
        return false;
      }
    }
    return true;
  }

  function cleanLegacyClause(text) {
    const cleaned = String(text || "")
      .trim()
      .replace(/^[:;,\s]+/, "")
      .replace(/[;,\s]+$/, "")
      .trim();
    return cleaned && /[\p{L}\p{N}]/u.test(cleaned) ? cleaned : "";
  }

  function findTopLevelClauseColon(text) {
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    let parenDepth = 0;
    let bracketDepth = 0;
    for (let i = 0; i < text.length - 1; i += 1) {
      const ch = text[i];
      if (ch === "`") {
        i = advanceBalancedBacktick(text, i, runsByLen);
        continue;
      }
      if (ch === "(") {
        parenDepth += 1;
      } else if (ch === ")") {
        parenDepth = Math.max(0, parenDepth - 1);
      } else if (ch === "[") {
        bracketDepth += 1;
      } else if (ch === "]") {
        bracketDepth = Math.max(0, bracketDepth - 1);
      } else if (
        ch === ":" &&
        parenDepth === 0 &&
        bracketDepth === 0 &&
        i >= 4 &&
        text[i + 1] === " "
      ) {
        const prefix = text.slice(0, i);
        if (/[\p{L}\p{N}]/u.test(prefix) && !LEGACY_URL_SCHEME_BEFORE_COLON_RE.test(prefix)) {
          return i;
        }
      }
    }
    return -1;
  }

  function splitBalancedSemicolons(text) {
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    const clauses = [];
    let parenDepth = 0;
    let bracketDepth = 0;
    let start = 0;

    for (let i = 0; i < text.length; i += 1) {
      const ch = text[i];
      if (ch === "`") {
        i = advanceBalancedBacktick(text, i, runsByLen);
        continue;
      }
      if (ch === "(") {
        parenDepth += 1;
      } else if (ch === ")") {
        parenDepth = Math.max(0, parenDepth - 1);
      } else if (ch === "[") {
        bracketDepth += 1;
      } else if (ch === "]") {
        bracketDepth = Math.max(0, bracketDepth - 1);
      } else if (ch === ";" && parenDepth === 0 && bracketDepth === 0) {
        const cleaned = cleanLegacyClause(text.slice(start, i));
        if (cleaned) {
          clauses.push(cleaned);
        }
        start = i + 1;
      }
    }
    if (start < text.length) {
      const cleaned = cleanLegacyClause(text.slice(start));
      if (cleaned) {
        clauses.push(cleaned);
      }
    }
    return clauses;
  }

  function splitBalancedCommaClauses(text) {
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    const rawClauses = [];
    let parenDepth = 0;
    let bracketDepth = 0;
    let start = 0;

    for (let i = 0; i < text.length; i += 1) {
      const ch = text[i];
      if (ch === "`") {
        i = advanceBalancedBacktick(text, i, runsByLen);
        continue;
      }
      if (ch === "(") {
        parenDepth += 1;
      } else if (ch === ")") {
        parenDepth = Math.max(0, parenDepth - 1);
      } else if (ch === "[") {
        bracketDepth += 1;
      } else if (ch === "]") {
        bracketDepth = Math.max(0, bracketDepth - 1);
      } else if (
        ch === "," &&
        parenDepth === 0 &&
        bracketDepth === 0 &&
        i + 1 < text.length &&
        (text[i + 1] === " " || text[i + 1] === "\t")
      ) {
        const cleaned = cleanLegacyClause(text.slice(start, i));
        if (cleaned) {
          rawClauses.push(cleaned);
        }
        start = i + 1;
      }
    }
    if (start < text.length) {
      const cleaned = cleanLegacyClause(text.slice(start));
      if (cleaned) {
        rawClauses.push(cleaned);
      }
    }
    if (rawClauses.length < 2) {
      return rawClauses;
    }
    const normalized = [];
    for (let i = 0; i < rawClauses.length; i += 1) {
      let item = rawClauses[i];
      if (i > 0) {
        const stripped = item.replace(/^and\s+(?=[\p{L}\p{N}`])/iu, "").trim();
        if (stripped && /[\p{L}\p{N}]/u.test(stripped)) {
          item = stripped;
        }
      }
      const cleaned = cleanLegacyClause(item);
      if (cleaned) {
        normalized.push(cleaned);
      }
    }
    return normalized;
  }

  function splitBalancedSentences(text) {
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    const sentences = [];
    let parenDepth = 0;
    let bracketDepth = 0;
    let start = 0;

    for (let i = 0; i < text.length; i += 1) {
      const ch = text[i];
      if (ch === "`") {
        i = advanceBalancedBacktick(text, i, runsByLen);
        continue;
      }
      if (ch === "(") {
        parenDepth += 1;
        continue;
      }
      if (ch === ")") {
        parenDepth = Math.max(0, parenDepth - 1);
        continue;
      }
      if (ch === "[") {
        bracketDepth += 1;
        continue;
      }
      if (ch === "]") {
        bracketDepth = Math.max(0, bracketDepth - 1);
        continue;
      }
      if (parenDepth !== 0 || bracketDepth !== 0) {
        continue;
      }
      if (ch !== "." && ch !== "!" && ch !== "?") {
        continue;
      }
      const next = i + 1 < text.length ? text[i + 1] : "";
      if (next !== " " && next !== "\t") {
        continue;
      }
      if (ch === ".") {
        const prev = i > 0 ? text[i - 1] : "";
        if (prev === ".") {
          continue;
        }
        const prefix = text.slice(start, i);
        if (LEGACY_SENTENCE_ABBREV_RE.test(prefix) || /(?:^|\s)\d+$/.test(prefix)) {
          continue;
        }
      }
      let nextWordIdx = i + 1;
      while (nextWordIdx < text.length && (text[nextWordIdx] === " " || text[nextWordIdx] === "\t")) {
        nextWordIdx += 1;
      }
      if (nextWordIdx >= text.length) {
        continue;
      }
      const nextChar = text[nextWordIdx];
      if (!/[\p{Lu}`]/u.test(nextChar)) {
        continue;
      }
      const cleaned = cleanLegacyClause(text.slice(start, i + 1));
      if (cleaned) {
        sentences.push(cleaned);
      }
      start = nextWordIdx;
      i = nextWordIdx - 1;
    }

    if (start < text.length) {
      const cleaned = cleanLegacyClause(text.slice(start));
      if (cleaned) {
        sentences.push(cleaned);
      }
    }
    return sentences;
  }

  function expandLegacyClauseChunk(chunk) {
    const semiClauses = splitBalancedSemicolons(chunk);
    if (semiClauses.length >= 2) {
      const firstColonIdx = findTopLevelClauseColon(semiClauses[0]);
      if (firstColonIdx !== -1) {
        const intro = cleanLegacyClause(semiClauses[0].slice(0, firstColonIdx));
        const firstItem = cleanLegacyClause(semiClauses[0].slice(firstColonIdx + 1));
        if (intro && firstItem) {
          return { intro, items: [firstItem, ...semiClauses.slice(1)] };
        }
      }
      return { intro: "", items: semiClauses };
    }

    const colonIdx = findTopLevelClauseColon(chunk);
    if (colonIdx !== -1) {
      const intro = cleanLegacyClause(chunk.slice(0, colonIdx));
      const rest = chunk.slice(colonIdx + 1).trim();
      if (intro && rest) {
        let items = splitBalancedSemicolons(rest);
        if (items.length < 2) {
          items = splitBalancedCommaClauses(rest);
        }
        if (items.length >= 2) {
          return { intro, items };
        }
      }
    }

    return null;
  }

  function parseLegacyDialogueBrick(normalizedText) {
    const collapsed = normalizedText.replace(/\s*\n\s*/g, " ").trim();
    if (!collapsed) {
      return null;
    }
    const sentences = splitBalancedSentences(collapsed);

    if (sentences.length <= 1) {
      const only = sentences[0] || collapsed;
      const expanded = expandLegacyClauseChunk(only);
      if (expanded) {
        if (expanded.intro && expanded.items.length >= 1) {
          return { lead: `${expanded.intro}:`, bullets: expanded.items };
        }
        if (expanded.items.length >= 2) {
          return { lead: expanded.items[0], bullets: expanded.items.slice(1) };
        }
      }
      const commaFallback = splitBalancedCommaClauses(only);
      if (commaFallback.length >= 3) {
        return { lead: commaFallback[0], bullets: commaFallback.slice(1) };
      }
      return null;
    }

    let lead = "";
    const bullets = [];
    const firstExpanded = expandLegacyClauseChunk(sentences[0]);
    if (firstExpanded && firstExpanded.intro) {
      lead = `${firstExpanded.intro}:`;
      bullets.push(...firstExpanded.items);
    } else if (firstExpanded && firstExpanded.items.length >= 2) {
      lead = firstExpanded.items[0];
      bullets.push(...firstExpanded.items.slice(1));
    } else {
      lead = sentences[0];
    }

    for (let i = 1; i < sentences.length; i += 1) {
      const sentence = sentences[i];
      const expanded = expandLegacyClauseChunk(sentence);
      if (expanded) {
        if (expanded.intro) {
          bullets.push(expanded.intro);
        }
        bullets.push(...expanded.items);
      } else {
        bullets.push(sentence);
      }
    }

    const cleanBullets = bullets.map(cleanLegacyClause).filter(Boolean);
    if (!lead || cleanBullets.length === 0) {
      return null;
    }
    return { lead, bullets: cleanBullets };
  }

  function renderLegacyDialogueBrickToFragment(normalizedText) {
    if (!isLegacyDialogueBrick(normalizedText)) {
      return null;
    }
    const parsed = parseLegacyDialogueBrick(normalizedText);
    if (!parsed || !parsed.lead || parsed.bullets.length === 0) {
      return null;
    }
    const fragment = document.createDocumentFragment();
    const leadP = el("p");
    leadP.appendChild(renderInlineMarkdown(parsed.lead));
    fragment.appendChild(leadP);

    const listEl = el("ul", "md-list md-ul");
    for (const bullet of parsed.bullets) {
      const li = el("li");
      li.appendChild(renderInlineMarkdown(bullet));
      listEl.appendChild(li);
    }
    fragment.appendChild(listEl);
    return { fragment, bulletCount: parsed.bullets.length };
  }

  function classifyDialogueBareToken(tokenText, afterText) {
    if (!tokenText) {
      return "";
    }
    if (DIALOGUE_BRANCH_RE.test(tokenText)) {
      const slashIdx = tokenText.indexOf("/");
      return /[A-Za-z0-9]/.test(tokenText.slice(slashIdx + 1)) ? "md-inline-code" : "";
    }
    if (resolveBoardArtifactTarget(tokenText)) {
      return "note-token note-token-artifact";
    }
    if (DIALOGUE_PATH_RE.test(tokenText)) {
      const slashIdx = tokenText.indexOf("/");
      return /[A-Za-z0-9]/.test(tokenText.slice(slashIdx + 1)) ? "md-inline-code" : "";
    }
    if (DIALOGUE_CSS_VAR_RE.test(tokenText)) {
      return "md-inline-code";
    }
    if (RUN_NOTE_TICKET_RE.test(tokenText)) {
      return "note-token note-token-ticket";
    }
    if (RUN_NOTE_SHA_RE.test(tokenText)) {
      return "note-token note-token-sha";
    }
    const ratioMatch = DIALOGUE_RATIO_RE.exec(tokenText);
    if (ratioMatch) {
      if (DIALOGUE_RATIO_NON_PASS_AFTER_RE.test(afterText || "")) {
        return "note-token note-token-tests-partial";
      }
      const normPassed = ratioMatch[1].replace(/^0+/, "") || "0";
      const normTotal = ratioMatch[2].replace(/^0+/, "") || "0";
      return normTotal !== "0" && normPassed === normTotal
        ? "note-token note-token-tests"
        : "note-token note-token-tests-partial";
    }
    return "";
  }

  function buildDialogueHighlightedTextFragment(text, followingText = "", options = {}) {
    if (!text) {
      return null;
    }
    DIALOGUE_BARE_TOKEN_RE.lastIndex = 0;
    let match = DIALOGUE_BARE_TOKEN_RE.exec(text);
    if (match === null) {
      return null;
    }

    const fragment = document.createDocumentFragment();
    let lastIdx = 0;
    let hasHighlight = false;

    while (match !== null) {
      const startIdx = match.index;
      const rawMatch = match[0];
      const trailingMatch = DIALOGUE_TRAILING_PUNCT_RE.exec(rawMatch);
      const trailingPunct = trailingMatch ? trailingMatch[0] : "";
      const tokenText = trailingPunct
        ? rawMatch.slice(0, rawMatch.length - trailingPunct.length)
        : rawMatch;
      const afterText =
        trailingPunct + text.slice(startIdx + rawMatch.length) + String(followingText || "");
      const tokenClass = classifyDialogueBareToken(tokenText, afterText);

      if (tokenClass) {
        if (startIdx > lastIdx) {
          fragment.appendChild(document.createTextNode(text.slice(lastIdx, startIdx)));
        }
        if (tokenClass === "note-token note-token-ticket") {
          fragment.appendChild(createTicketJumpToken(tokenText));
        } else if (tokenClass === "note-token note-token-artifact") {
          fragment.appendChild(createArtifactJumpToken(tokenText, options));
        } else {
          fragment.appendChild(el("code", tokenClass, tokenText));
        }
        if (trailingPunct) {
          fragment.appendChild(document.createTextNode(trailingPunct));
        }
        hasHighlight = true;
        lastIdx = startIdx + rawMatch.length;
      }
      match = DIALOGUE_BARE_TOKEN_RE.exec(text);
    }

    if (!hasHighlight) {
      return null;
    }
    if (lastIdx < text.length) {
      fragment.appendChild(document.createTextNode(text.slice(lastIdx)));
    }
    return fragment;
  }

  function tryUpgradeInlineCodeJumpToken(codeEl, options = {}) {
    if (!codeEl || codeEl.nodeType !== 1) {
      return null;
    }
    const classList = codeEl.classList;
    const isInlineCode = classList
      ? classList.contains("md-inline-code") &&
        !classList.contains("md-file-link") &&
        !classList.contains("note-token")
      : /\bmd-inline-code\b/.test(String(codeEl.className || "")) &&
        !/\bmd-file-link\b/.test(String(codeEl.className || "")) &&
        !/\bnote-token\b/.test(String(codeEl.className || ""));
    if (!isInlineCode) {
      return null;
    }
    const trimmed = String(codeEl.textContent || "").trim();
    if (!trimmed) {
      return null;
    }
    if (RUN_NOTE_TICKET_RE.test(trimmed)) {
      return createTicketJumpToken(trimmed);
    }
    if (resolveBoardArtifactTarget(trimmed)) {
      return createArtifactJumpToken(trimmed, options);
    }
    return null;
  }

  function collectFollowingInlineText(childList, startIdx, baseTrailing) {
    let out = "";
    for (let j = startIdx + 1; j < childList.length; j += 1) {
      const sib = childList[j];
      if (!sib) {
        continue;
      }
      if (sib.nodeType === 3) {
        out += typeof sib.nodeValue === "string" ? sib.nodeValue : String(sib.textContent ?? "");
      } else if (sib.nodeType === 1) {
        const sibTag = String(sib.tagName || "").toUpperCase();
        if (DIALOGUE_TOKEN_BLOCK_TAGS.has(sibTag)) {
          return out;
        }
        out += String(sib.textContent ?? "");
      }
      if (out.length >= DIALOGUE_TRAILING_CONTEXT_MAX_CHARS) {
        return out.slice(0, DIALOGUE_TRAILING_CONTEXT_MAX_CHARS);
      }
    }
    if (baseTrailing && out.length < DIALOGUE_TRAILING_CONTEXT_MAX_CHARS) {
      out += baseTrailing;
    }
    return out.length > DIALOGUE_TRAILING_CONTEXT_MAX_CHARS
      ? out.slice(0, DIALOGUE_TRAILING_CONTEXT_MAX_CHARS)
      : out;
  }

  function highlightDialogueTechnicalTokensInElement(
    rootEl,
    inheritedTrailing = "",
    options = {}
  ) {
    if (!rootEl || rootEl.nodeType !== 1) {
      return;
    }
    const tagName = String(rootEl.tagName || "").toUpperCase();
    if (DIALOGUE_TOKEN_SKIP_TAGS.has(tagName)) {
      return;
    }
    const childList = rootEl.childNodes
      ? Array.from(rootEl.childNodes)
      : Array.isArray(rootEl.children)
        ? Array.from(rootEl.children)
        : [];
    if (childList.length === 0) {
      return;
    }

    const baseTrailing = DIALOGUE_TOKEN_BLOCK_TAGS.has(tagName) ? "" : String(inheritedTrailing || "");

    if (typeof rootEl.replaceChild === "function") {
      for (let idx = 0; idx < childList.length; idx += 1) {
        const child = childList[idx];
        if (!child) {
          continue;
        }
        const childTrailing = collectFollowingInlineText(childList, idx, baseTrailing);
        if (child.nodeType === 3) {
          const rawText =
            typeof child.nodeValue === "string"
              ? child.nodeValue
              : String(child.textContent ?? "");
          const frag = buildDialogueHighlightedTextFragment(rawText, childTrailing, options);
          if (frag) {
            rootEl.replaceChild(frag, child);
          }
        } else if (child.nodeType === 1) {
          const childTag = String(child.tagName || "").toUpperCase();
          if (childTag === "CODE") {
            const upgraded = tryUpgradeInlineCodeJumpToken(child, options);
            if (upgraded) {
              rootEl.replaceChild(upgraded, child);
            }
          } else if (!DIALOGUE_TOKEN_SKIP_TAGS.has(childTag)) {
            highlightDialogueTechnicalTokensInElement(child, childTrailing, options);
          }
        }
      }
      return;
    }

    let mutated = false;
    const nextNodes = [];
    for (let idx = 0; idx < childList.length; idx += 1) {
      const child = childList[idx];
      if (!child) {
        continue;
      }
      const childTrailing = collectFollowingInlineText(childList, idx, baseTrailing);
      if (child.nodeType === 3) {
        const rawText =
          typeof child.nodeValue === "string"
            ? child.nodeValue
            : String(child.textContent ?? "");
        const frag = buildDialogueHighlightedTextFragment(rawText, childTrailing, options);
        if (frag) {
          mutated = true;
          nextNodes.push(frag);
        } else {
          nextNodes.push(child);
        }
      } else if (child.nodeType === 1) {
        const childTag = String(child.tagName || "").toUpperCase();
        if (childTag === "CODE") {
          const upgraded = tryUpgradeInlineCodeJumpToken(child, options);
          if (upgraded) {
            mutated = true;
            nextNodes.push(upgraded);
          } else {
            nextNodes.push(child);
          }
        } else {
          if (!DIALOGUE_TOKEN_SKIP_TAGS.has(childTag)) {
            highlightDialogueTechnicalTokensInElement(child, childTrailing, options);
          }
          nextNodes.push(child);
        }
      } else {
        nextNodes.push(child);
      }
    }
    if (mutated) {
      clearNode(rootEl);
      for (const node of nextNodes) {
        rootEl.appendChild(node);
      }
    }
  }

  function createClampableMarkdown({
    text,
    fallback = "—",
    clampClass = "md-clamped-msg",
    maxLines = MSG_CLAMP_4_LINES,
    maxChars = MSG_CLAMP_4_CHARS,
    key = "",
    bodyClass = "boss-dialogue-msg-body",
    noteIdPrefix = "boss-msg",
    enhanceDialogue = true,
    allowClamp = true,
    project = "",
  }) {
    const normalized = normalizeClampText(text);
    const wrap = el("div", "clampable-block");
    const bodyEl = el("div", `${bodyClass} md-prose`);
    wrap.appendChild(bodyEl);

    if (!normalized) {
      bodyEl.appendChild(el("p", "md-empty", fallback));
      return wrap;
    }

    const legacyBrick = enhanceDialogue
      ? renderLegacyDialogueBrickToFragment(normalized)
      : null;
    if (legacyBrick) {
      bodyEl.appendChild(legacyBrick.fragment);
    } else {
      bodyEl.appendChild(renderMarkdownToFragment(normalized, fallback));
    }
    if (enhanceDialogue) {
      highlightDialogueTechnicalTokensInElement(bodyEl, "", { project });
    }
    const needsClamp =
      allowClamp &&
      (shouldClampMarkdown(normalized, maxChars, maxLines) ||
        Boolean(legacyBrick && legacyBrick.bulletCount >= 3));
    if (!needsClamp) {
      return wrap;
    }

    clampDomSeq += 1;
    const noteId = `${noteIdPrefix}-${shortHash(key || normalized)}-${clampDomSeq}`;
    bodyEl.id = noteId;

    const isExpanded = Boolean(key && state.expandedNotes.has(key));
    bodyEl.classList.toggle(clampClass, !isExpanded);

    const toggleBtn = el("button", "btn-text-toggle", isExpanded ? "Show less" : "Show more");
    toggleBtn.type = "button";
    toggleBtn.setAttribute("aria-expanded", String(isExpanded));
    toggleBtn.setAttribute("aria-controls", noteId);
    toggleBtn.addEventListener("click", () => {
      const currentlyExpanded = !bodyEl.classList.contains(clampClass);
      const nextExpanded = !currentlyExpanded;
      if (key) {
        setNoteExpanded(key, nextExpanded);
      }
      bodyEl.classList.toggle(clampClass, !nextExpanded);
      toggleBtn.textContent = nextExpanded ? "Show less" : "Show more";
      toggleBtn.setAttribute("aria-expanded", String(nextExpanded));
    });
    wrap.appendChild(toggleBtn);

    return wrap;
  }

  function summarizeBoardFiles(files) {
    let screenshotsCount = 0;
    let docsCount = 0;
    for (const filePath of files) {
      const lower = String(filePath || "").toLowerCase();
      if (
        lower.startsWith("screenshots/") ||
        lower.endsWith(".png") ||
        lower.endsWith(".jpg") ||
        lower.endsWith(".jpeg") ||
        lower.endsWith(".webp")
      ) {
        screenshotsCount += 1;
      } else {
        docsCount += 1;
      }
    }
    const parts = [];
    if (docsCount > 0) {
      parts.push(`${docsCount} doc${docsCount === 1 ? "" : "s"}`);
    }
    if (screenshotsCount > 0) {
      parts.push(`${screenshotsCount} screenshot${screenshotsCount === 1 ? "" : "s"}`);
    }
    return parts.length > 0 ? parts.join(" · ") : `${files.length} files`;
  }

  function setBadge(node, label, variant) {
    node.textContent = label;
    node.className = `badge badge-${variant}`;
  }

  function collectorStatusMeta(status) {
    if (status === "ok") {
      return { label: "OK", variant: "ok" };
    }
    if (status === "degraded") {
      return { label: "Degraded", variant: "warn" };
    }
    return { label: "Unavailable", variant: "danger" };
  }

  function setNotice(node, message, variantOrDanger = false) {
    if (!node) {
      return;
    }
    if (!message) {
      node.textContent = "";
      node.className = "alert-banner hidden";
      return;
    }
    node.textContent = message;
    if (variantOrDanger === true || variantOrDanger === "danger") {
      node.className = "alert-banner alert-danger";
    } else if (variantOrDanger === "ok") {
      node.className = "alert-banner alert-ok";
    } else {
      node.className = "alert-banner";
    }
  }

  function formatBytes(bytes) {
    if (bytes === null || bytes === undefined || Number.isNaN(Number(bytes))) {
      return "N/A";
    }
    const units = ["B", "KiB", "MiB", "GiB", "TiB"];
    let value = Number(bytes);
    let idx = 0;
    while (value >= 1024 && idx < units.length - 1) {
      value /= 1024;
      idx += 1;
    }
    const decimals = idx >= 3 ? 2 : idx >= 1 ? 1 : 0;
    return `${value.toFixed(decimals)} ${units[idx]}`;
  }

  function formatPercent(value) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) {
      return "N/A";
    }
    return `${Number(value).toFixed(1)}%`;
  }

  function formatDuration(seconds) {
    const total = Math.max(0, Math.floor(Number(seconds) || 0));
    const days = Math.floor(total / 86400);
    const hours = Math.floor((total % 86400) / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const secs = total % 60;
    if (days > 0) {
      return `${days}d ${hours}h`;
    }
    if (hours > 0) {
      return `${hours}h ${minutes}m`;
    }
    if (minutes > 0) {
      return `${minutes}m ${secs}s`;
    }
    return `${secs}s`;
  }

  function formatUptime(seconds) {
    if (
      seconds === null ||
      seconds === undefined ||
      typeof seconds === "boolean" ||
      seconds === ""
    ) {
      return "N/A";
    }
    const numeric = Number(seconds);
    if (!Number.isFinite(numeric) || numeric < 0) {
      return "N/A";
    }
    return formatDuration(numeric);
  }

  function renderFooter(dashboard) {
    if (els.footerGitCommit) {
      const commit =
        typeof dashboard?.git_commit === "string" && dashboard.git_commit.trim()
          ? dashboard.git_commit.trim()
          : "N/A";
      els.footerGitCommit.textContent = commit;
    }

    if (els.footerHostUptime) {
      const metrics = dashboard?.metrics;
      const uptimeSeconds = metrics ? metrics.uptime_seconds : null;
      const uptimeSource =
        metrics && typeof metrics.uptime_source === "string" && metrics.uptime_source.trim()
          ? metrics.uptime_source.trim()
          : null;

      els.footerHostUptime.textContent = formatUptime(uptimeSeconds);
      if (uptimeSource) {
        setCustomTooltip(els.footerHostUptime, `Source: ${uptimeSource}`);
        els.footerHostUptime.setAttribute("tabindex", "0");
      } else {
        setCustomTooltip(els.footerHostUptime, null);
        els.footerHostUptime.removeAttribute("tabindex");
      }
    }
  }

  function formatTimestamp(isoString) {
    if (!isoString) {
      return "—";
    }
    const parsed = new Date(isoString);
    if (Number.isNaN(parsed.getTime())) {
      return isoString;
    }
    return parsed.toLocaleString(undefined, {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    });
  }

  function progressLevel(percent) {
    if (percent >= 90) {
      return "level-danger";
    }
    if (percent >= 75) {
      return "level-warn";
    }
    return "";
  }

  function cpuProgressLevel(percent) {
    const value = Number(percent);
    if (!Number.isFinite(value) || value < 70) {
      return "";
    }
    if (value > 90) {
      return "level-danger";
    }
    return "level-warn";
  }

  function sanitizeCpuLoadSample(value) {
    if (value === null || value === undefined || value === "") {
      return 0;
    }
    const num = Number(value);
    if (!Number.isFinite(num) || num < 0) {
      return 0;
    }
    return num;
  }

  function computeCpuUtilizationPercent(load1m, cpuCount) {
    if (
      load1m === null ||
      load1m === undefined ||
      load1m === "" ||
      cpuCount === null ||
      cpuCount === undefined ||
      cpuCount === ""
    ) {
      return 0;
    }
    const load = Number(load1m);
    const cores = Number(cpuCount);
    if (!Number.isFinite(load) || !Number.isFinite(cores) || cores <= 0 || load <= 0) {
      return 0;
    }
    const raw = (load / cores) * 100;
    if (!Number.isFinite(raw)) {
      return 0;
    }
    return Math.max(0, Math.min(100, raw));
  }

  function formatCoreCount(cpuCount) {
    const count = Number(cpuCount);
    const safeCount = Number.isFinite(count) && count > 0 ? Math.floor(count) : 0;
    return `${safeCount} ${safeCount === 1 ? "core" : "cores"}`;
  }

  function recordCpuLoadHistory(history, cpu) {
    const next = Array.isArray(history)
      ? history.filter((v) => typeof v === "number" && Number.isFinite(v) && v >= 0)
      : [];
    if (!cpu || typeof cpu !== "object") {
      return next.slice(-MAX_CPU_SPARKLINE_POINTS);
    }
    if (next.length === 0) {
      const load15 = sanitizeCpuLoadSample(cpu.load_15m);
      const load5 = sanitizeCpuLoadSample(cpu.load_5m);
      const load1 = sanitizeCpuLoadSample(cpu.load_1m);
      next.push(load15, load5, load1);
    } else if (
      cpu.load_1m !== null &&
      cpu.load_1m !== undefined &&
      cpu.load_1m !== "" &&
      Number.isFinite(Number(cpu.load_1m))
    ) {
      next.push(sanitizeCpuLoadSample(cpu.load_1m));
    }
    if (next.length > MAX_CPU_SPARKLINE_POINTS) {
      return next.slice(next.length - MAX_CPU_SPARKLINE_POINTS);
    }
    return next;
  }

  function buildCpuSparklineGeometry(samples) {
    const rawList = Array.isArray(samples) && samples.length > 0 ? samples : [0];
    const clean = rawList.map((v) => sanitizeCpuLoadSample(v));
    let peak = 0;
    let minVal = clean[0];
    for (let i = 0; i < clean.length; i += 1) {
      if (clean[i] > peak) {
        peak = clean[i];
      }
      if (clean[i] < minVal) {
        minVal = clean[i];
      }
    }
    const latest = clean[clean.length - 1];
    const plotSeries = clean.length === 1 ? [clean[0], clean[0]] : clean;
    const isAllZero = peak === 0;
    const isFlatNonZero = !isAllZero && minVal === peak;
    const yMax = isAllZero ? 0.01 : isFlatNonZero ? peak * 1.25 : Math.max(peak, 0.01);
    const ySpan = CPU_SPARKLINE_BOTTOM_Y - CPU_SPARKLINE_TOP_PAD;

    const points = plotSeries.map((val, idx) => {
      const x = (idx / (plotSeries.length - 1)) * CPU_SPARKLINE_WIDTH;
      let y;
      if (isAllZero) {
        y = 24.5;
      } else {
        const ratio = Math.max(0, Math.min(1, val / yMax));
        y = CPU_SPARKLINE_BOTTOM_Y - ratio * ySpan;
      }
      return {
        x: Number(x.toFixed(2)),
        y: Number(y.toFixed(2)),
      };
    });

    const lineSegments = points.map((pt, idx) => `${idx === 0 ? "M" : "L"} ${pt.x.toFixed(2)} ${pt.y.toFixed(2)}`);
    const linePath = lineSegments.join(" ");
    const firstPt = points[0];
    const lastPt = points[points.length - 1];
    const areaPath = `${linePath} L ${lastPt.x.toFixed(2)} ${CPU_SPARKLINE_HEIGHT.toFixed(2)} L ${firstPt.x.toFixed(2)} ${CPU_SPARKLINE_HEIGHT.toFixed(2)} Z`;

    return {
      points,
      linePath,
      areaPath,
      peak,
      latest,
      yMax,
      sampleCount: clean.length,
    };
  }

  function createCpuSparkline(samples, utilPct, cpuCount) {
    const geom = buildCpuSparklineGeometry(samples);
    const levelClass = cpuProgressLevel(utilPct);
    const coreText = formatCoreCount(cpuCount);
    const latestText = geom.latest.toFixed(2);
    const peakText = geom.peak.toFixed(2);
    const scaleMaxText = geom.yMax.toFixed(2);

    const tooltipText = `CPU 1m load trend (${geom.sampleCount}/${MAX_CPU_SPARKLINE_POINTS} samples) · Latest ${latestText} · Peak ${peakText} · Scale 0–${scaleMaxText}`;
    const sparklineAria = `CPU 1-minute load trend across ${geom.sampleCount} samples: latest ${latestText}, peak ${peakText}, ${utilPct.toFixed(1)}% of ${coreText}`;

    const block = el("div", "cpu-sparkline-block");
    const frame = el("div", `cpu-sparkline-frame ${levelClass}`.trim());
    frame.setAttribute("tabindex", "0");
    setCustomTooltip(frame, tooltipText, sparklineAria);

    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", `cpu-sparkline-svg ${levelClass}`.trim());
    svg.setAttribute("viewBox", `0 0 ${CPU_SPARKLINE_WIDTH} ${CPU_SPARKLINE_HEIGHT}`);
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", sparklineAria);
    svg.setAttribute("focusable", "false");

    const area = document.createElementNS(SVG_NS, "path");
    area.setAttribute("class", "cpu-sparkline-area");
    area.setAttribute("d", geom.areaPath);
    svg.appendChild(area);

    const line = document.createElementNS(SVG_NS, "path");
    line.setAttribute("class", "cpu-sparkline-line");
    line.setAttribute("d", geom.linePath);
    line.setAttribute("fill", "none");
    line.setAttribute("stroke-width", "1.75");
    line.setAttribute("stroke-linecap", "round");
    line.setAttribute("stroke-linejoin", "round");
    line.setAttribute("vector-effect", "non-scaling-stroke");
    svg.appendChild(line);

    frame.appendChild(svg);
    block.appendChild(frame);

    const caption = el("div", "cpu-sparkline-caption");
    caption.appendChild(el("span", "cpu-sparkline-caption-label", "Load trend"));
    caption.appendChild(el("span", "cpu-sparkline-caption-peak mono", `Peak ${peakText}`));
    block.appendChild(caption);

    return block;
  }

  function createProgressBar(percent, label, levelResolver = progressLevel) {
    const numeric = Number(percent);
    const clamped = Number.isFinite(numeric) ? Math.max(0, Math.min(100, numeric)) : 0;
    const track = el("div", "progress-track");
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-label", label);
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", "100");
    track.setAttribute("aria-valuenow", String(Math.round(clamped)));

    const resolveLevel = typeof levelResolver === "function" ? levelResolver : progressLevel;
    const fill = el("div", `progress-fill ${resolveLevel(clamped)}`.trim());
    fill.style.width = `${clamped}%`;
    track.appendChild(fill);
    return track;
  }

  function createDetailRow(label, value) {
    const row = el("div", "metric-detail-row");
    row.appendChild(el("span", "", label));
    row.appendChild(el("span", "mono", value));
    return row;
  }

  function loadSavedMetricsWindow() {
    const allowed = new Set(["15m", "1h", "6h", "24h", "7d"]);
    try {
      const saved =
        typeof window !== "undefined" && window.localStorage
          ? window.localStorage.getItem("nostromo_hq_metrics_window")
          : null;
      if (saved && allowed.has(saved)) {
        return saved;
      }
    } catch {
      // Ignore storage failures
    }
    return "1h";
  }

  function syncMetricsWindowButtons(activeWindow) {
    if (!els.metricsWindowSwitch || typeof els.metricsWindowSwitch.querySelectorAll !== "function") {
      return;
    }
    const btns = els.metricsWindowSwitch.querySelectorAll("[data-metrics-window]");
    for (const btn of btns) {
      const w = btn.getAttribute("data-metrics-window");
      const isAct = w === activeWindow;
      btn.classList.toggle("is-active", isAct);
      btn.setAttribute("aria-pressed", String(isAct));
    }
  }

  async function fetchMetricsHistory(windowKey = null) {
    const win = windowKey || state.metricsHistoryWindow || "1h";
    state.metricsHistoryWindow = win;
    syncMetricsWindowButtons(win);
    try {
      const resp = await fetch(`/api/metrics/history?window=${encodeURIComponent(win)}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!resp.ok) return;
      const payload = await resp.json();
      if (payload && payload.window === state.metricsHistoryWindow) {
        state.metricsHistory = payload;
        if (state.latestMetrics) {
          renderMetrics(state.latestMetrics);
        }
      }
    } catch {
      // Degrade silently to in-memory sparkline
    }
  }

  function syncMetricsReportWindowButtons(activeWindow) {
    if (
      !els.metricsReportWindowSwitch ||
      typeof els.metricsReportWindowSwitch.querySelectorAll !== "function"
    ) {
      return;
    }
    const btns = els.metricsReportWindowSwitch.querySelectorAll("[data-report-window]");
    for (const btn of btns) {
      const w = btn.getAttribute("data-report-window");
      const isAct = w === activeWindow;
      btn.classList.toggle("is-active", isAct);
      btn.setAttribute("aria-pressed", String(isAct));
    }
  }

  function formatChartAxisTime(epochSec, windowKey) {
    if (!Number.isFinite(epochSec)) return "—";
    const d = new Date(epochSec * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    if (windowKey === "7d") {
      return `${pad(d.getDate())}.${pad(d.getMonth() + 1)} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
    }
    return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function formatChartFullTime(epochSec) {
    if (!Number.isFinite(epochSec)) return "—";
    const d = new Date(epochSec * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(d.getDate())}.${pad(d.getMonth() + 1)} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  }

  function buildMetricsReportChartsSection(points, windowKey) {
    const validPoints = Array.isArray(points)
      ? points.filter((p) => p && typeof p.ts === "number" && Number.isFinite(p.ts))
      : [];
    if (validPoints.length < 2 || typeof document.createElementNS !== "function") {
      return null;
    }

    const section = el("div", "metrics-charts-section");

    const inspector = el("div", "metrics-chart-inspector mono");
    inspector.setAttribute("aria-live", "polite");
    const defaultInspectorHint =
      "Hover or drag across any graph to inspect exact readings at any timestamp";
    inspector.textContent = defaultInspectorHint;
    section.appendChild(inspector);

    const grid = el("div", "metrics-charts-grid");
    const chartControllers = [];

    const fmtVal = (v, digits = 1, suffix = "") =>
      v === null || v === undefined || !Number.isFinite(Number(v))
        ? "—"
        : `${Number(v).toFixed(digits)}${suffix}`;

    const setHoverIndex = (idx) => {
      if (idx === null || idx < 0 || idx >= validPoints.length) {
        inspector.textContent = defaultInspectorHint;
        inspector.classList.remove("is-active");
        for (const ctrl of chartControllers) {
          ctrl.setCrosshair(null);
        }
        return;
      }
      const pt = validPoints[idx];
      inspector.classList.add("is-active");
      clearNode(inspector);
      inspector.appendChild(el("span", "metrics-inspector-ts", formatChartFullTime(pt.ts)));
      const parts = [
        `Load ${fmtVal(pt.load_1m, 2)}${pt.load_1m_max != null ? ` (pk ${fmtVal(pt.load_1m_max, 2)})` : ""}`,
        `CPU ${fmtVal(pt.cpu_temp_c, 1, "°C")}`,
        `NVMe ${fmtVal(pt.nvme_temp_c, 1, "°C")}`,
        `RAM ${fmtVal(pt.host_mem_pct, 1, "%")}`,
        `Budget ${fmtVal(pt.cgroup_mem_pct, 1, "%")}`,
        `CPU Q ${fmtVal(pt.psi_cpu, 1, "%")}`,
        `LAN ↓${fmtVal(pt.net_rx_kbps, 1)} / ↑${fmtVal(pt.net_tx_kbps, 1)} KB/s`,
      ];
      for (const txt of parts) {
        inspector.appendChild(el("span", "metrics-inspector-chip", txt));
      }
      for (const ctrl of chartControllers) {
        ctrl.setCrosshair(idx);
      }
    };

    const buildChartCard = (cfg) => {
      const card = el(
        "div",
        `metrics-chart-card${cfg.wide ? " metrics-chart-card-wide" : ""}`
      );
      const header = el("div", "metrics-chart-header");
      header.appendChild(el("span", "metrics-chart-title", cfg.title));
      const legend = el("div", "metrics-chart-legend");
      for (const s of cfg.series) {
        const item = el("span", "metrics-chart-legend-item");
        const dot = el("span", `metrics-chart-dot ${s.colorClass}`);
        if (s.dashed) dot.classList.add("is-dashed");
        item.appendChild(dot);
        item.appendChild(el("span", "", s.label));
        legend.appendChild(item);
      }
      header.appendChild(legend);
      card.appendChild(header);

      const W = cfg.wide ? 880 : 440;
      const H = cfg.wide ? 128 : 148;
      const padL = 42;
      const padR = 12;
      const padT = 10;
      const padB = 22;
      const plotW = W - padL - padR;
      const plotH = H - padT - padB;

      // Determine Y bounds across all series
      let rawMin = cfg.minY !== undefined ? cfg.minY : Infinity;
      let rawMax = cfg.maxY !== undefined ? cfg.maxY : -Infinity;
      for (const s of cfg.series) {
        for (const p of validPoints) {
          const val = p[s.key];
          if (typeof val === "number" && Number.isFinite(val)) {
            if (cfg.minY === undefined && val < rawMin) rawMin = val;
            if (cfg.maxY === undefined && val > rawMax) rawMax = val;
          }
        }
      }
      if (cfg.refLine && typeof cfg.refLine.value === "number") {
        if (cfg.maxY === undefined && cfg.refLine.value > rawMax) rawMax = cfg.refLine.value;
        if (cfg.minY === undefined && cfg.refLine.value < rawMin) rawMin = cfg.refLine.value;
      }
      if (!Number.isFinite(rawMin)) rawMin = 0;
      if (!Number.isFinite(rawMax)) rawMax = 1;
      if (cfg.minCeiling !== undefined && rawMax < cfg.minCeiling) rawMax = cfg.minCeiling;
      if (rawMax <= rawMin) rawMax = rawMin + 1;
      const yRange = rawMax - rawMin;
      const yMin = cfg.minY !== undefined ? cfg.minY : Math.max(0, rawMin - yRange * 0.08);
      const yMax = cfg.maxY !== undefined ? cfg.maxY : rawMax + yRange * 0.12;

      const xFor = (i) =>
        validPoints.length <= 1
          ? padL + plotW / 2
          : padL + (i / (validPoints.length - 1)) * plotW;
      const yFor = (val) => {
        const clamped = Math.min(Math.max(val, yMin), yMax);
        return padT + plotH - ((clamped - yMin) / (yMax - yMin)) * plotH;
      };

      const svg = document.createElementNS(SVG_NS, "svg");
      svg.setAttribute("class", "metrics-chart-svg");
      svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
      svg.setAttribute("role", "img");
      svg.setAttribute("aria-label", `${cfg.title} over ${windowKey}`);

      // Horizontal gridlines & Y labels (top, mid, bottom)
      const yTicks = [yMax, (yMax + yMin) / 2, yMin];
      for (const tick of yTicks) {
        const y = yFor(tick);
        const line = document.createElementNS(SVG_NS, "line");
        line.setAttribute("x1", String(padL));
        line.setAttribute("x2", String(W - padR));
        line.setAttribute("y1", y.toFixed(1));
        line.setAttribute("y2", y.toFixed(1));
        line.setAttribute("class", "metrics-chart-gridline");
        svg.appendChild(line);

        const label = document.createElementNS(SVG_NS, "text");
        label.setAttribute("x", String(padL - 6));
        label.setAttribute("y", (y + 3.5).toFixed(1));
        label.setAttribute("text-anchor", "end");
        label.setAttribute("class", "metrics-chart-axis-text");
        label.textContent = cfg.formatY ? cfg.formatY(tick) : `${tick.toFixed(0)}`;
        svg.appendChild(label);
      }

      // Optional threshold / reference line (e.g. 75°C thermal guard)
      if (cfg.refLine && cfg.refLine.value >= yMin && cfg.refLine.value <= yMax) {
        const ry = yFor(cfg.refLine.value);
        const rLine = document.createElementNS(SVG_NS, "line");
        rLine.setAttribute("x1", String(padL));
        rLine.setAttribute("x2", String(W - padR));
        rLine.setAttribute("y1", ry.toFixed(1));
        rLine.setAttribute("y2", ry.toFixed(1));
        rLine.setAttribute("class", `metrics-chart-refline ${cfg.refLine.colorClass || ""}`);
        svg.appendChild(rLine);

        if (cfg.refLine.label) {
          const rLbl = document.createElementNS(SVG_NS, "text");
          rLbl.setAttribute("x", String(W - padR - 2));
          rLbl.setAttribute("y", (ry - 3).toFixed(1));
          rLbl.setAttribute("text-anchor", "end");
          rLbl.setAttribute("class", `metrics-chart-ref-label ${cfg.refLine.colorClass || ""}`);
          rLbl.textContent = cfg.refLine.label;
          svg.appendChild(rLbl);
        }
      }

      // Plot each series (area optional + stroke polyline)
      const hoverDots = [];
      for (const s of cfg.series) {
        const coords = [];
        for (let i = 0; i < validPoints.length; i += 1) {
          const v = validPoints[i][s.key];
          if (typeof v === "number" && Number.isFinite(v)) {
            coords.push({ i, x: xFor(i), y: yFor(v) });
          }
        }
        if (coords.length >= 2) {
          if (s.area) {
            const areaD = [
              `M ${coords[0].x.toFixed(1)} ${(padT + plotH).toFixed(1)}`,
              ...coords.map((c) => `L ${c.x.toFixed(1)} ${c.y.toFixed(1)}`),
              `L ${coords[coords.length - 1].x.toFixed(1)} ${(padT + plotH).toFixed(1)}`,
              "Z",
            ].join(" ");
            const areaPath = document.createElementNS(SVG_NS, "path");
            areaPath.setAttribute("d", areaD);
            areaPath.setAttribute("class", `metrics-chart-area ${s.colorClass}`);
            svg.appendChild(areaPath);
          }
          const lineD = coords
            .map((c, idx) => `${idx === 0 ? "M" : "L"} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`)
            .join(" ");
          const linePath = document.createElementNS(SVG_NS, "path");
          linePath.setAttribute("d", lineD);
          linePath.setAttribute(
            "class",
            `metrics-chart-line ${s.colorClass}${s.dashed ? " is-dashed" : ""}`
          );
          svg.appendChild(linePath);
        }
        const dot = document.createElementNS(SVG_NS, "circle");
        dot.setAttribute("r", "3.8");
        dot.setAttribute("class", `metrics-chart-hover-dot ${s.colorClass} hidden`);
        svg.appendChild(dot);
        hoverDots.push({ series: s, dot });
      }

      // X-axis start, middle, end labels
      const midIdx = Math.floor((validPoints.length - 1) / 2);
      const xLabels = [
        { idx: 0, anchor: "start" },
        { idx: midIdx, anchor: "middle" },
        { idx: validPoints.length - 1, anchor: "end" },
      ];
      for (const xl of xLabels) {
        const t = document.createElementNS(SVG_NS, "text");
        t.setAttribute("x", xFor(xl.idx).toFixed(1));
        t.setAttribute("y", String(H - 5));
        t.setAttribute("text-anchor", xl.anchor);
        t.setAttribute("class", "metrics-chart-axis-text");
        t.textContent = formatChartAxisTime(validPoints[xl.idx].ts, windowKey);
        svg.appendChild(t);
      }

      // Synchronized crosshair line
      const crosshair = document.createElementNS(SVG_NS, "line");
      crosshair.setAttribute("y1", String(padT));
      crosshair.setAttribute("y2", String(padT + plotH));
      crosshair.setAttribute("class", "metrics-chart-crosshair hidden");
      svg.appendChild(crosshair);

      // Transparent pointer overlay for hover & drag inspection
      const overlay = document.createElementNS(SVG_NS, "rect");
      overlay.setAttribute("x", String(padL));
      overlay.setAttribute("y", String(padT));
      overlay.setAttribute("width", String(plotW));
      overlay.setAttribute("height", String(plotH));
      overlay.setAttribute("class", "metrics-chart-overlay");
      svg.appendChild(overlay);

      const resolveIndexFromEvent = (evt) => {
        if (!evt || typeof svg.getBoundingClientRect !== "function") return null;
        const rect = svg.getBoundingClientRect();
        if (!rect || rect.width <= 0) return null;
        const relX = ((evt.clientX - rect.left) / rect.width) * W;
        const ratio = Math.min(Math.max((relX - padL) / plotW, 0), 1);
        return Math.round(ratio * (validPoints.length - 1));
      };

      if (typeof overlay.addEventListener === "function") {
        overlay.addEventListener("pointermove", (evt) => {
          setHoverIndex(resolveIndexFromEvent(evt));
        });
        overlay.addEventListener("pointerdown", (evt) => {
          setHoverIndex(resolveIndexFromEvent(evt));
        });
        overlay.addEventListener("pointerleave", () => {
          setHoverIndex(null);
        });
      }

      chartControllers.push({
        setCrosshair(idx) {
          if (idx === null) {
            crosshair.classList.add("hidden");
            for (const hd of hoverDots) hd.dot.classList.add("hidden");
            return;
          }
          const cx = xFor(idx);
          crosshair.setAttribute("x1", cx.toFixed(1));
          crosshair.setAttribute("x2", cx.toFixed(1));
          crosshair.classList.remove("hidden");
          const pt = validPoints[idx];
          for (const hd of hoverDots) {
            const v = pt[hd.series.key];
            if (typeof v === "number" && Number.isFinite(v)) {
              hd.dot.setAttribute("cx", cx.toFixed(1));
              hd.dot.setAttribute("cy", yFor(v).toFixed(1));
              hd.dot.classList.remove("hidden");
            } else {
              hd.dot.classList.add("hidden");
            }
          }
        },
      });

      card.appendChild(svg);
      grid.appendChild(card);
    };

    buildChartCard({
      title: "CPU Load (1m)",
      minY: 0,
      minCeiling: 4.5,
      formatY: (v) => v.toFixed(1),
      refLine: { value: 4.0, label: "4-core cap", colorClass: "is-muted" },
      series: [
        { key: "load_1m", label: "Avg Load", colorClass: "is-blue", area: true },
        { key: "load_1m_max", label: "Peak", colorClass: "is-amber", dashed: true },
      ],
    });

    buildChartCard({
      title: "Thermals (°C)",
      minY: 30,
      minCeiling: 85,
      formatY: (v) => `${v.toFixed(0)}°`,
      refLine: { value: 75, label: "75°C guard", colorClass: "is-danger" },
      series: [
        { key: "cpu_temp_c", label: "CPU Temp", colorClass: "is-amber", area: true },
        { key: "cpu_temp_max_c", label: "CPU Peak", colorClass: "is-danger", dashed: true },
        { key: "nvme_temp_c", label: "NVMe SSD", colorClass: "is-green" },
      ],
    });

    buildChartCard({
      title: "Memory Usage (%)",
      minY: 0,
      maxY: 100,
      formatY: (v) => `${v.toFixed(0)}%`,
      series: [
        { key: "host_mem_pct", label: "Host RAM", colorClass: "is-blue", area: true },
        { key: "cgroup_mem_pct", label: "Agent Budget", colorClass: "is-purple" },
      ],
    });

    buildChartCard({
      title: "Bottleneck Queues (%)",
      minY: 0,
      minCeiling: 25,
      formatY: (v) => `${v.toFixed(0)}%`,
      series: [
        { key: "psi_cpu", label: "CPU Queue", colorClass: "is-amber", area: true },
        { key: "psi_io", label: "Disk Queue", colorClass: "is-purple" },
        { key: "psi_mem", label: "RAM Queue", colorClass: "is-danger" },
      ],
    });

    buildChartCard({
      title: "LAN Throughput (KB/s)",
      wide: true,
      minY: 0,
      minCeiling: 50,
      formatY: (v) => (v >= 1000 ? `${(v / 1000).toFixed(1)}M` : `${v.toFixed(0)}K`),
      series: [
        { key: "net_tx_kbps", label: "↑ Upload", colorClass: "is-green", area: true },
        { key: "net_rx_kbps", label: "↓ Download", colorClass: "is-blue" },
      ],
    });

    section.appendChild(grid);
    return section;
  }

  function renderMetricsReport(report, historyPayload = null) {
    if (!els.metricsReportBody) return;
    clearNode(els.metricsReportBody);
    if (els.metricsReportMeta) {
      els.metricsReportMeta.textContent = `${report.window} · ${report.sample_count || 0} samples`;
    }
    if (!report || !report.sample_count) {
      els.metricsReportBody.appendChild(
        el(
          "div",
          "empty-state",
          "No historical metrics recorded for this timeframe yet. Samples are captured every 30 seconds."
        )
      );
      return;
    }

    const fmtNum = (val, digits = 1, suffix = "") =>
      val === null || val === undefined ? "—" : `${Number(val).toFixed(digits)}${suffix}`;

    const kpis = el("div", "metrics-report-kpis");
    const addKpi = (label, value, sub) => {
      const box = el("div", "metrics-report-kpi");
      box.appendChild(el("span", "metrics-report-kpi-label", label));
      box.appendChild(el("span", "metrics-report-kpi-val mono", value));
      box.appendChild(el("span", "metrics-report-kpi-sub mono", sub));
      kpis.appendChild(box);
    };

    const loadStat = report.load_1m || {};
    const memStat = report.host_mem_pct || {};
    const tempStat = report.cpu_temp_c || {};
    const nvmeStat = report.nvme_temp_c || {};
    const swapStat = report.swap_used_mib || {};

    addKpi(
      "CPU Load (1m)",
      `avg ${fmtNum(loadStat.avg, 2)}`,
      `min ${fmtNum(loadStat.min, 2)} · peak ${fmtNum(loadStat.max, 2)}`
    );
    addKpi(
      "Host Memory",
      `avg ${fmtNum(memStat.avg, 1, "%")}`,
      `min ${fmtNum(memStat.min, 1, "%")} · peak ${fmtNum(memStat.max, 1, "%")}`
    );
    addKpi(
      "CPU Temp",
      `avg ${fmtNum(tempStat.avg, 1, "°C")}`,
      `peak ${fmtNum(tempStat.max, 1, "°C")} · ${report.hot_samples_count || 0} samples ≥75°C`
    );
    addKpi(
      "NVMe SSD Temp",
      `avg ${fmtNum(nvmeStat.avg, 1, "°C")}`,
      `min ${fmtNum(nvmeStat.min, 1, "°C")} · peak ${fmtNum(nvmeStat.max, 1, "°C")}`
    );
    addKpi(
      "Peak Bottleneck Queue",
      `CPU ${fmtNum(report.psi_cpu_max, 1, "%")}`,
      `RAM ${fmtNum(report.psi_mem_max, 1, "%")} · Disk ${fmtNum(report.psi_io_max, 1, "%")}`
    );
    addKpi(
      "Swap & Coverage",
      `peak ${fmtNum(swapStat.max, 0, " MiB")}`,
      `${report.first_sample_at ? formatTimestamp(report.first_sample_at) : "—"} → ${report.last_sample_at ? formatTimestamp(report.last_sample_at) : "—"}`
    );
    els.metricsReportBody.appendChild(kpis);

    const historyPoints =
      historyPayload && Array.isArray(historyPayload.points) ? historyPayload.points : [];
    const chartsSection = buildMetricsReportChartsSection(historyPoints, report.window || "24h");
    if (chartsSection) {
      els.metricsReportBody.appendChild(chartsSection);
    }

    const buckets = Array.isArray(report.buckets) ? report.buckets : [];
    if (buckets.length > 0) {
      const wrap = el("div", "metrics-report-table-wrap");
      const table = el("table", "metrics-report-table mono");
      const thead = el("thead");
      const headRow = el("tr");
      for (const col of [
        "Period",
        "Samples",
        "Load Avg / Peak",
        "RAM Avg / Peak",
        "CPU Temp Avg / Peak",
        "NVMe Peak",
        "CPU Queue Peak",
        "LAN ↓ / ↑ KB/s",
      ]) {
        headRow.appendChild(el("th", "", col));
      }
      thead.appendChild(headRow);
      table.appendChild(thead);

      const tbody = el("tbody");
      for (const b of buckets) {
        const tr = el("tr");
        tr.appendChild(el("td", "", b.period_label || "—"));
        tr.appendChild(el("td", "", String(b.sample_count || 0)));
        tr.appendChild(el("td", "", `${fmtNum(b.load_1m_avg, 2)} / ${fmtNum(b.load_1m_max, 2)}`));
        tr.appendChild(
          el("td", "", `${fmtNum(b.host_mem_avg, 1, "%")} / ${fmtNum(b.host_mem_max, 1, "%")}`)
        );
        tr.appendChild(
          el("td", "", `${fmtNum(b.cpu_temp_avg, 1, "°C")} / ${fmtNum(b.cpu_temp_max, 1, "°C")}`)
        );
        tr.appendChild(el("td", "", fmtNum(b.nvme_temp_max, 1, "°C")));
        tr.appendChild(el("td", "", fmtNum(b.psi_cpu_max, 1, "%")));
        tr.appendChild(el("td", "", `${fmtNum(b.net_rx_avg, 1)} / ${fmtNum(b.net_tx_avg, 1)}`));
        tbody.appendChild(tr);
      }
      table.appendChild(tbody);
      wrap.appendChild(table);
      els.metricsReportBody.appendChild(wrap);
    }
  }

  async function fetchMetricsReport(windowKey = null) {
    const win = windowKey || state.metricsReportWindow || "24h";
    state.metricsReportWindow = win;
    syncMetricsReportWindowButtons(win);
    setNotice(els.metricsReportError, null);
    try {
      const [reportResp, historyResp] = await Promise.all([
        fetch(`/api/metrics/report?window=${encodeURIComponent(win)}`, {
          headers: { Accept: "application/json" },
          cache: "no-store",
        }),
        fetch(`/api/metrics/history?window=${encodeURIComponent(win)}`, {
          headers: { Accept: "application/json" },
          cache: "no-store",
        }),
      ]);
      if (!reportResp.ok) {
        throw new Error(`Failed to load report (HTTP ${reportResp.status})`);
      }
      const data = await reportResp.json();
      const historyData = historyResp && historyResp.ok ? await historyResp.json() : null;
      renderMetricsReport(data, historyData);
    } catch (err) {
      setNotice(
        els.metricsReportError,
        err && err.message ? err.message : "Could not load historical metrics report.",
        true
      );
    }
  }

  function closeMetricsReportModal({ restoreFocus = true, fromPopstate = false } = {}) {
    if (!els.metricsReportBackdrop) return;
    const prevTrigger = state.metricsReportTriggerEl;
    state.metricsReportModalOpen = false;
    state.metricsReportTriggerEl = null;
    els.metricsReportBackdrop.classList.add("hidden");
    els.metricsReportBackdrop.setAttribute("aria-hidden", "true");
    setNotice(els.metricsReportError, null);
    if (state.metricsReportHistoryPushed) {
      state.metricsReportHistoryPushed = false;
      if (
        !fromPopstate &&
        typeof window !== "undefined" &&
        window.history &&
        window.history.state &&
        typeof window.history.state === "object" &&
        window.history.state.__hqMetricsReportModal &&
        typeof window.history.back === "function"
      ) {
        state.ignoringOverlayPopstate = true;
        try {
          window.history.back();
        } catch (_backErr) {
          state.ignoringOverlayPopstate = false;
        }
      }
    }
    if (
      restoreFocus &&
      prevTrigger &&
      prevTrigger.isConnected !== false &&
      typeof prevTrigger.focus === "function"
    ) {
      prevTrigger.focus();
    }
  }

  function openMetricsReportModal(triggerEl = null) {
    if (!els.metricsReportBackdrop) return;
    hideDarkTooltip();
    state.metricsReportModalOpen = true;
    state.metricsReportTriggerEl = triggerEl || document.activeElement || els.metricsReportBtn || null;
    if (
      !state.metricsReportHistoryPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.pushState === "function"
    ) {
      try {
        const prevState =
          window.history.state && typeof window.history.state === "object"
            ? window.history.state
            : {};
        window.history.pushState({ ...prevState, __hqMetricsReportModal: true }, "");
        state.metricsReportHistoryPushed = true;
      } catch (_histErr) {
        state.metricsReportHistoryPushed = false;
      }
    }
    els.metricsReportBackdrop.classList.remove("hidden");
    els.metricsReportBackdrop.setAttribute("aria-hidden", "false");
    if (els.metricsReportModal && typeof els.metricsReportModal.focus === "function") {
      els.metricsReportModal.focus();
    }
    void fetchMetricsReport(state.metricsHistoryWindow || state.metricsReportWindow || "24h");
  }

  async function setPowerProfile(profileName) {
    try {
      const resp = await fetch("/api/power-profile", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ profile: profileName }),
      });
      if (!resp.ok) return;
      const updated = await resp.json();
      if (updated && updated.profile) {
        state.powerProfile = updated;
        if (state.latestMetrics) {
          renderMetrics(state.latestMetrics);
        }
      }
    } catch {
      // Ignore transient network errors
    }
  }

  function renderMetrics(metrics) {
    state.latestMetrics = metrics;
    const statusInfo = collectorStatusMeta(metrics.status);
    setBadge(els.metricsStatusBadge, statusInfo.label, statusInfo.variant);
    els.metricsSource.textContent = metrics.source ? "host-pulse" : "host-pulse (unavailable)";
    setNotice(els.metricsNotice, metrics.error, metrics.status === "unavailable");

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

    if (!metrics.cpu || !metrics.memory || !metrics.disk || !metrics.cgroup) {
      const empty = el("div", "empty-state");
      empty.appendChild(el("span", "badge badge-danger", "Unavailable"));
      empty.appendChild(
        el("span", "empty-state-title", "Host & cgroup metrics could not be collected.")
      );
      swapChildren(els.metricsBody, empty);
      return;
    }

    const grid = el("div", "metrics-grid");

    // CPU Card
    const cpu = metrics.cpu;
    const load1m = sanitizeCpuLoadSample(cpu.load_1m);
    const load5m = sanitizeCpuLoadSample(cpu.load_5m);
    const load15m = sanitizeCpuLoadSample(cpu.load_15m);
    const coreCountLabel = formatCoreCount(cpu.cpu_count);
    const cpuUtilPct = computeCpuUtilizationPercent(cpu.load_1m, cpu.cpu_count);
    state.cpuLoadHistory = recordCpuLoadHistory(state.cpuLoadHistory, cpu);

    const cpuCard = el("article", "metric-card metric-card-cpu");
    const cpuHeader = el("div", "metric-card-header");
    cpuHeader.appendChild(el("h3", "metric-card-title", "CPU Load (1m / 5m / 15m)"));
    cpuHeader.appendChild(el("span", "badge badge-info", coreCountLabel));
    cpuCard.appendChild(cpuHeader);
    cpuCard.appendChild(
      el(
        "div",
        "metric-primary mono",
        `${load1m.toFixed(2)} / ${load5m.toFixed(2)} / ${load15m.toFixed(2)}`
      )
    );
    cpuCard.appendChild(
      createProgressBar(
        cpuUtilPct,
        `CPU 1-minute load utilization (${cpuUtilPct.toFixed(1)}% of ${coreCountLabel})`,
        cpuProgressLevel
      )
    );
    const cpuDetails = el("div", "metric-detail-list");
    const cpuCueRow = createDetailRow(
      "Utilization (1m)",
      `${cpuUtilPct.toFixed(1)}% of ${coreCountLabel}`
    );
    cpuCueRow.classList.add("cpu-load-cue-row");
    cpuDetails.appendChild(cpuCueRow);
    cpuDetails.appendChild(
      createDetailRow(
        "Tasks (running / total)",
        `${cpu.running_tasks} / ${cpu.total_tasks}`
      )
    );
    cpuCard.appendChild(cpuDetails);
    const histPoints =
      state.metricsHistory && Array.isArray(state.metricsHistory.points)
        ? state.metricsHistory.points
            .map((p) => (p.load_1m_max !== null && p.load_1m_max !== undefined ? p.load_1m_max : p.load_1m))
            .filter((v) => typeof v === "number" && Number.isFinite(v))
        : [];
    const sparkSamples = histPoints.length >= 2 ? histPoints : state.cpuLoadHistory;
    const sparkBlock = createCpuSparkline(sparkSamples, cpuUtilPct, cpu.cpu_count);
    if (
      state.metricsHistory &&
      state.metricsHistory.sample_count > 0 &&
      typeof sparkBlock.querySelector === "function"
    ) {
      const capLabel = sparkBlock.querySelector(".cpu-sparkline-caption-label");
      if (capLabel) {
        capLabel.textContent = `${state.metricsHistory.window} trend (${state.metricsHistory.sample_count})`;
      }
    }
    cpuCard.appendChild(sparkBlock);
    const perCoreList =
      metrics.hardware && Array.isArray(metrics.hardware.per_core_cpu)
        ? metrics.hardware.per_core_cpu
        : [];
    if (perCoreList.length > 0) {
      const coreWrap = el("div", "per-core-wrap");
      const coreGrid = el("div", "per-core-grid");
      for (const item of perCoreList) {
        const col = el("div", "per-core-col");
        col.tabIndex = 0;
        const userP = Math.max(0, Math.min(100, Number(item.user_pct || 0)));
        const sysP = Math.max(0, Math.min(100 - userP, Number(item.system_pct || 0)));
        const ioP = Math.max(0, Math.min(100 - userP - sysP, Number(item.iowait_pct || 0)));
        const totalP = Math.max(0, Math.min(100, Number(item.total_pct || 0)));
        setCustomTooltip(
          col,
          `Core ${item.core} · ${totalP.toFixed(0)}% — Apps ${userP.toFixed(0)}% · Kernel ${sysP.toFixed(0)}% · I/O ${ioP.toFixed(0)}%`
        );
        col.appendChild(el("span", "per-core-label mono", `C${item.core}`));
        const bar = el("div", "per-core-bar");
        const sUser = el("span", "per-core-seg-user");
        if (sUser.style) sUser.style.width = `${userP.toFixed(1)}%`;
        const sSys = el("span", "per-core-seg-sys");
        if (sSys.style) sSys.style.width = `${sysP.toFixed(1)}%`;
        const sIo = el("span", "per-core-seg-io");
        if (sIo.style) sIo.style.width = `${ioP.toFixed(1)}%`;
        bar.appendChild(sUser);
        bar.appendChild(sSys);
        bar.appendChild(sIo);
        col.appendChild(bar);
        col.appendChild(el("span", "per-core-pct mono", `${Math.round(totalP)}%`));
        coreGrid.appendChild(col);
      }
      coreWrap.appendChild(coreGrid);
      const legend = el("div", "per-core-legend");
      const addLegend = (cls, text) => {
        const it = el("span", "per-core-legend-item");
        it.appendChild(el("span", `per-core-dot ${cls}`));
        it.appendChild(el("span", "", text));
        legend.appendChild(it);
      };
      addLegend("is-user", "Apps");
      addLegend("is-sys", "Kernel");
      addLegend("is-io", "I/O");
      coreWrap.appendChild(legend);
      cpuCard.appendChild(coreWrap);
    }
    grid.appendChild(cpuCard);

    // Memory Card (DOM index 1; visually Row 2 Left via CSS order: 3)
    const memCard = el("article", "metric-card metric-card-memory");
    const memHeader = el("div", "metric-card-header");
    memHeader.appendChild(el("h3", "metric-card-title", "Host Memory"));
    memHeader.appendChild(
      el("span", "badge badge-info", formatPercent(metrics.memory.used_percent))
    );
    memCard.appendChild(memHeader);
    memCard.appendChild(
      el(
        "div",
        "metric-primary mono",
        `${formatBytes(metrics.memory.used_bytes)} / ${formatBytes(metrics.memory.total_bytes)}`
      )
    );
    memCard.appendChild(createProgressBar(metrics.memory.used_percent, "Host memory used percent"));
    const memDetails = el("div", "metric-detail-list");
    memDetails.appendChild(
      createDetailRow("Available", formatBytes(metrics.memory.available_bytes))
    );
    memDetails.appendChild(createDetailRow("Free", formatBytes(metrics.memory.free_bytes)));
    memCard.appendChild(memDetails);
    grid.appendChild(memCard);

    // Disk Card (DOM index 2; visually Row 2 Right via CSS order: 4)
    const diskCard = el("article", "metric-card metric-card-disk");
    const diskHeader = el("div", "metric-card-header");
    diskHeader.appendChild(el("h3", "metric-card-title", `Disk (${metrics.disk.mount})`));
    diskHeader.appendChild(
      el("span", "badge badge-info", formatPercent(metrics.disk.used_percent))
    );
    diskCard.appendChild(diskHeader);
    diskCard.appendChild(
      el(
        "div",
        "metric-primary mono",
        `${formatBytes(metrics.disk.used_bytes)} / ${formatBytes(metrics.disk.total_bytes)}`
      )
    );
    diskCard.appendChild(createProgressBar(metrics.disk.used_percent, "Root disk used percent"));
    const diskDetails = el("div", "metric-detail-list");
    diskDetails.appendChild(createDetailRow("Free", formatBytes(metrics.disk.free_bytes)));
    diskCard.appendChild(diskDetails);
    grid.appendChild(diskCard);

    // Agent Resource Budget (DOM index 3; visually Row 1 Right beside CPU Load via CSS order: 2)
    const cg = metrics.cgroup;
    const cgCard = el("article", "metric-card metric-card-budget");
    const cgHeader = el("div", "metric-card-header");
    const cgTitle = el("h3", "metric-card-title", "Agent Resource Budget");
    if (cg.path) {
      setCustomTooltip(cgTitle, `Cgroup path: ${cg.path}`);
    }
    cgHeader.appendChild(cgTitle);
    cgHeader.appendChild(
      el(
        "span",
        `badge ${cg.available ? "badge-ok" : "badge-warn"}`,
        cg.available ? "Active" : "Unavailable"
      )
    );
    cgCard.appendChild(cgHeader);

    if (cg.available) {
      const memMaxText = cg.memory_max_bytes !== null ? formatBytes(cg.memory_max_bytes) : "Unlimited";
      const hasSplit =
        typeof cg.memory_working_bytes === "number" && typeof cg.memory_cache_bytes === "number";
      const primaryBytes = hasSplit ? cg.memory_working_bytes : cg.memory_current_bytes;
      const workingPct =
        hasSplit && typeof cg.memory_working_percent === "number"
          ? cg.memory_working_percent
          : cg.memory_used_percent;
      cgCard.appendChild(
        el("div", "metric-primary mono", `${formatBytes(primaryBytes)} / ${memMaxText}`)
      );
      if (hasSplit && cg.memory_max_bytes && cg.memory_max_bytes > 0) {
        const track = el("div", "progress-track progress-track-stacked");
        track.setAttribute("role", "progressbar");
        track.setAttribute("aria-label", "Agent working memory and reclaimable cache");
        const appPct = Math.max(0, Math.min(100, Number(workingPct || 0)));
        const cachePct = Math.max(
          0,
          Math.min(100 - appPct, (cg.memory_cache_bytes / cg.memory_max_bytes) * 100)
        );
        const appFill = el("div", `progress-fill ${progressLevel(appPct)}`);
        if (appFill.style) appFill.style.width = `${appPct.toFixed(1)}%`;
        const cacheFill = el("div", "progress-fill-cache");
        if (cacheFill.style) cacheFill.style.width = `${cachePct.toFixed(1)}%`;
        track.appendChild(appFill);
        track.appendChild(cacheFill);
        cgCard.appendChild(track);
      } else if (cg.memory_used_percent !== null) {
        cgCard.appendChild(createProgressBar(cg.memory_used_percent, "Agent memory used percent"));
      }
      const cgDetails = el("div", "metric-detail-list");
      if (hasSplit) {
        cgDetails.appendChild(
          createDetailRow(
            "Apps / Cache",
            `${formatBytes(cg.memory_working_bytes)} apps · ${formatBytes(cg.memory_cache_bytes)} cache`
          )
        );
      }
      cgDetails.appendChild(
        createDetailRow(
          "Memory Caps",
          `Soft ${cg.memory_high_bytes !== null ? formatBytes(cg.memory_high_bytes) : "Unlim"} · Hard ${memMaxText}`
        )
      );
      const totalHostCores = cpu && cpu.cpu_count ? cpu.cpu_count : null;
      const cpuCapText =
        cg.cpu_max_cores !== null
          ? totalHostCores
            ? `${cg.cpu_max_cores.toFixed(1)} of ${totalHostCores} cores`
            : `${cg.cpu_max_cores.toFixed(1)}c`
          : "Unlimited";
      cgDetails.appendChild(
        createDetailRow(
          "CPU & Processes",
          `${cpuCapText} · ${cg.pids_current ?? "N/A"} / ${cg.pids_max ?? "Unlim"} procs`
        )
      );
      cgCard.appendChild(cgDetails);
    } else {
      cgCard.appendChild(
        el("div", "metric-detail-list", "Agent resource limits are not available on this host.")
      );
    }

    const activeProfile =
      (state.powerProfile && state.powerProfile.profile) || "balanced";
    const profileDesc =
      (state.powerProfile && state.powerProfile.description) ||
      "Balanced (2 crews · 4 cores · thermal guard 75°C)";
    const powerBlock = el("div", "power-profile-block");
    const powerRow = el("div", "power-profile-row");
    const powerLabel = el("span", "power-profile-label", "Fan / Power Mode");
    setCustomTooltip(
      powerLabel,
      "Throttle CPU cores & parallel crews to keep this mini PC cool and quiet"
    );
    powerRow.appendChild(powerLabel);
    const powerSwitch = el("div", "power-profile-switch");
    powerSwitch.setAttribute("role", "group");
    powerSwitch.setAttribute("aria-label", "Mini-PC fan and power throttle profile");
    const profileDefs = [
      { id: "quiet", label: "Quiet", tip: "1 crew max · 2 cores · quiet fan" },
      { id: "balanced", label: "Balanced", tip: "2 crews · 4 cores · 75°C thermal guard" },
      { id: "full", label: "Full", tip: "2 crews · all 6 cores uncapped" },
    ];
    for (const pDef of profileDefs) {
      const pBtn = el(
        "button",
        `power-profile-btn${activeProfile === pDef.id ? " is-active" : ""}`,
        pDef.label
      );
      pBtn.type = "button";
      pBtn.setAttribute("data-power-profile", pDef.id);
      pBtn.setAttribute("aria-pressed", String(activeProfile === pDef.id));
      setCustomTooltip(pBtn, pDef.tip);
      if (typeof pBtn.addEventListener === "function") {
        pBtn.addEventListener("click", () => {
          void setPowerProfile(pDef.id);
        });
      }
      powerSwitch.appendChild(pBtn);
    }
    powerRow.appendChild(powerSwitch);
    powerBlock.appendChild(powerRow);
    powerBlock.appendChild(el("div", "power-profile-desc mono", profileDesc));
    cgCard.appendChild(powerBlock);
    grid.appendChild(cgCard);

    // Optional Hardware Thermals & System Pressure Cards (TKT-0056)
    const hw = metrics.hardware || null;
    if (hw) {
      const hasTemps =
        hw.cpu_temp_c !== null && hw.cpu_temp_c !== undefined ||
        hw.nvme_temp_c !== null && hw.nvme_temp_c !== undefined ||
        hw.chipset_temp_c !== null && hw.chipset_temp_c !== undefined;
      if (hasTemps) {
        const tempCard = el("article", "metric-card metric-card-thermals");
        const tempHeader = el("div", "metric-card-header");
        tempHeader.appendChild(el("h3", "metric-card-title", "Thermals"));
        const maxTemp = Math.max(
          Number(hw.cpu_temp_c || 0),
          Number(hw.nvme_temp_c || 0),
          Number(hw.chipset_temp_c || 0)
        );
        const tempBadgeVariant = maxTemp >= 80 ? "badge-danger" : maxTemp >= 65 ? "badge-warn" : "badge-ok";
        tempHeader.appendChild(
          el("span", `badge ${tempBadgeVariant}`, maxTemp >= 80 ? "Hot" : maxTemp >= 65 ? "Warm" : "Cool")
        );
        tempCard.appendChild(tempHeader);

        const rows = el("div", "thermal-rows");
        const addThermal = (label, val, warmThresh, hotThresh) => {
          if (val === null || val === undefined) return;
          const num = Number(val);
          const row = el("div", "thermal-row");
          row.appendChild(el("span", "detail-label", label));
          const barWrap = el("div", "thermal-bar-wrap");
          const tone = num >= hotThresh ? "is-hot" : num >= warmThresh ? "is-warm" : "is-cool";
          const fill = el("div", `thermal-bar-fill ${tone}`);
          if (fill.style) fill.style.width = `${Math.max(5, Math.min(100, num)).toFixed(0)}%`;
          barWrap.appendChild(fill);
          row.appendChild(barWrap);
          row.appendChild(el("span", "detail-value mono", `${num.toFixed(1)}°C`));
          rows.appendChild(row);
        };
        addThermal("CPU Package", hw.cpu_temp_c, 65, 80);
        addThermal("NVMe SSD", hw.nvme_temp_c, 55, 70);
        addThermal("Chipset", hw.chipset_temp_c, 65, 80);
        tempCard.appendChild(rows);
        if (
          state.metricsHistory &&
          state.metricsHistory.peak_cpu_temp_c !== null &&
          state.metricsHistory.peak_cpu_temp_c !== undefined
        ) {
          tempCard.appendChild(
            el(
              "div",
              "metrics-history-peak-note mono",
              `${state.metricsHistory.window} peak CPU: ${Number(state.metricsHistory.peak_cpu_temp_c).toFixed(1)}°C`
            )
          );
        }
        grid.appendChild(tempCard);
      }

      const hasPressureOrNet = Boolean(
        hw.psi_cpu || hw.psi_memory || hw.psi_io || hw.swap_total_mib !== null || hw.nic
      );
      if (hasPressureOrNet) {
        const psCard = el("article", "metric-card metric-card-pressure");
        const psHeader = el("div", "metric-card-header");
        psHeader.appendChild(el("h3", "metric-card-title", "Bottlenecks, Swap & Net"));
        const maxPsi = Math.max(
          hw.psi_cpu ? Number(hw.psi_cpu.avg10 || 0) : 0,
          hw.psi_memory ? Number(hw.psi_memory.avg10 || 0) : 0,
          hw.psi_io ? Number(hw.psi_io.avg10 || 0) : 0
        );
        psHeader.appendChild(
          el("span", `badge ${maxPsi > 10 ? "badge-warn" : "badge-ok"}`, maxPsi > 10 ? "Busy" : "Calm")
        );
        psCard.appendChild(psHeader);

        if (hw.psi_cpu || hw.psi_memory || hw.psi_io) {
          const psiRow = el("div", "psi-row");
          const addPsi = (label, plainResource, metric) => {
            const val = metric ? Number(metric.avg10 || 0) : 0;
            const chip = el("div", `psi-chip${val > 10 ? " is-alert" : ""}`);
            chip.tabIndex = 0;
            if (metric) {
              setCustomTooltip(
                chip,
                `${label}: % of time programs had to wait in line for ${plainResource} (10s: ${val.toFixed(1)}% · 60s: ${Number(metric.avg60 || 0).toFixed(1)}%)`
              );
            }
            chip.appendChild(el("span", "psi-chip-label", label));
            chip.appendChild(el("span", "psi-chip-val mono", metric ? `${val.toFixed(1)}%` : "—"));
            psiRow.appendChild(chip);
          };
          addPsi("CPU Queue", "CPU cores", hw.psi_cpu);
          addPsi("RAM Queue", "memory", hw.psi_memory);
          addPsi("Disk Queue", "NVMe disk I/O", hw.psi_io);
          psCard.appendChild(psiRow);
        }

        const psDetails = el("div", "metric-detail-list");
        if (hw.swap_total_mib !== null && hw.swap_total_mib !== undefined) {
          const usedMib = Number(hw.swap_used_mib || 0);
          const totalMib = Number(hw.swap_total_mib || 0);
          const swapLabel = `${formatRssMib(usedMib)} / ${formatRssMib(totalMib)}`;
          psDetails.appendChild(createDetailRow("Swap", swapLabel));
        }
        if (hw.nic) {
          const fmtRate = (kbps) => {
            if (kbps === null || kbps === undefined) return "—";
            const v = Number(kbps);
            return v >= 1024 ? `${(v / 1024).toFixed(2)} MB/s` : `${v.toFixed(1)} KB/s`;
          };
          psDetails.appendChild(
            createDetailRow(
              `LAN (${hw.nic.interface})`,
              `↓ ${fmtRate(hw.nic.rx_kbps)} · ↑ ${fmtRate(hw.nic.tx_kbps)}`
            )
          );
        }
        psCard.appendChild(psDetails);
        grid.appendChild(psCard);
      }
    }

    swapChildren(els.metricsBody, grid);
  }

  function normalizeDirtyFiles(project) {
    if (!project || !Array.isArray(project.dirty_files)) {
      return [];
    }
    const entries = [];
    for (const entry of project.dirty_files) {
      if (!entry || typeof entry !== "object") {
        continue;
      }
      const rawPath =
        entry.path === null || entry.path === undefined ? "" : String(entry.path);
      if (!rawPath) {
        continue;
      }
      const rawStatus =
        entry.status === null || entry.status === undefined
          ? "?"
          : String(entry.status).trim() || "?";
      entries.push({ status: rawStatus, path: rawPath });
    }
    return entries;
  }

  function dirtyStatusToneClass(status) {
    const code = String(status || "").trim().toUpperCase();
    if (!code || code === "??") {
      return "is-untracked";
    }
    if (code.includes("R") || code.includes("C")) {
      return "is-renamed";
    }
    if (code.includes("M") || code.includes("U") || code.includes("T")) {
      return "is-modified";
    }
    if (code.includes("D")) {
      return "is-deleted";
    }
    if (code.includes("A")) {
      return "is-added";
    }
    return "is-untracked";
  }

  function buildDirtyPillTooltip(dirtyCount, dirtyFiles, isExpanded) {
    const lines = [];
    if (dirtyFiles.length > 0) {
      const preview = dirtyFiles.slice(0, TOOLTIP_MAX_DIRTY_FILES);
      for (const entry of preview) {
        lines.push(`${entry.status} ${entry.path}`);
      }
      const remaining = Math.max(0, dirtyCount - preview.length);
      if (remaining > 0) {
        lines.push(`… +${remaining} more`);
      }
    } else {
      lines.push(`Dirty files (${dirtyCount})`);
    }
    lines.push(isExpanded ? "Click to hide" : "Click to inspect");
    return lines.join("\n");
  }

  function buildDirtyPillAriaLabel(dirtyCount, isExpanded) {
    return `Dirty (${dirtyCount}) — ${isExpanded ? "hide" : "inspect"} dirty files`;
  }

  function renderUnifiedDiffLines(container, rawDiffText) {
    if (!container) return;
    if (typeof clearNode === "function") {
      clearNode(container);
    } else {
      container.textContent = "";
    }
    const text =
      typeof rawDiffText === "string" && rawDiffText.trim()
        ? rawDiffText
        : "Working tree is clean.";
    const lines = text.split(/\r?\n/);
    const frag =
      typeof document.createDocumentFragment === "function"
        ? document.createDocumentFragment()
        : container;
    for (const line of lines) {
      let tone = "is-ctx";
      if (
        line.startsWith("diff --git") ||
        line.startsWith("index ") ||
        line.startsWith("--- ") ||
        line.startsWith("+++ ") ||
        line.startsWith("new file mode") ||
        line.startsWith("deleted file mode") ||
        line.startsWith("rename ") ||
        line.startsWith("Binary files ")
      ) {
        tone = "is-meta";
      } else if (line.startsWith("@@")) {
        tone = "is-hunk";
      } else if (line.startsWith("+")) {
        tone = "is-add";
      } else if (line.startsWith("-")) {
        tone = "is-del";
      }
      const lineEl = el("span", `workspace-dirty-diff-line ${tone}`, line || " ");
      frag.appendChild(lineEl);
    }
    if (frag !== container) {
      container.appendChild(frag);
    }
  }

  function buildWorkspaceDirtyPanel(
    panelId,
    dirtyCount,
    dirtyFiles,
    isExpanded,
    projectName = ""
  ) {
    const panel = el(
      "div",
      isExpanded ? "workspace-dirty-panel" : "workspace-dirty-panel hidden"
    );
    panel.id = panelId;
    panel.setAttribute("role", "region");
    panel.setAttribute("aria-label", `Dirty files (${dirtyCount})`);

    const headerEl = el("div", "workspace-dirty-header", `Dirty files (${dirtyCount})`);
    const safeProject = typeof projectName === "string" ? projectName.trim() : "";

    let statusNoteEl = null;
    let diffPreviewEl = null;

    if (safeProject) {
      const topRow = el("div", "workspace-dirty-top-row");
      topRow.appendChild(headerEl);

      const actions = el("div", "workspace-dirty-actions");
      statusNoteEl = el("div", "workspace-dirty-action-note hidden");
      diffPreviewEl = el("pre", "workspace-dirty-diff mono hidden");

      const showNote = (text, isError = false) => {
        if (!statusNoteEl) return;
        statusNoteEl.textContent = text;
        statusNoteEl.classList.toggle("hidden", !text);
        statusNoteEl.classList.toggle("is-error", Boolean(isError));
      };

      const diffBtn = el("button", "btn-ghost workspace-dirty-action-btn", "Diff");
      diffBtn.type = "button";
      diffBtn.setAttribute("data-tooltip", "Preview git diff for these dirty files");
      diffBtn.addEventListener("click", async (event) => {
        if (event && typeof event.stopPropagation === "function") event.stopPropagation();
        if (!diffPreviewEl) return;
        if (!diffPreviewEl.classList.contains("hidden")) {
          diffPreviewEl.classList.add("hidden");
          diffBtn.classList.remove("is-active");
          return;
        }
        diffBtn.disabled = true;
        showNote("Loading diff…");
        try {
          const resp = await fetch(
            `/api/projects/${encodeURIComponent(safeProject)}/git/diff`,
            { headers: { Accept: "application/json" }, cache: "no-store" }
          );
          const payload = await resp.json().catch(() => ({}));
          if (!resp.ok) {
            throw new Error(payload.detail || `Failed to load diff (HTTP ${resp.status})`);
          }
          renderUnifiedDiffLines(
            diffPreviewEl,
            payload.diff_text || "Working tree is clean."
          );
          diffPreviewEl.classList.remove("hidden");
          diffBtn.classList.add("is-active");
          showNote("");
        } catch (err) {
          showNote(err && err.message ? err.message : "Could not load diff.", true);
        } finally {
          diffBtn.disabled = false;
        }
      });

      const stashBtn = el("button", "btn-secondary workspace-dirty-action-btn", "Stash");
      stashBtn.type = "button";
      stashBtn.setAttribute(
        "data-tooltip",
        "Safely stash dirty changes (reversible via git stash pop) so repo becomes clean"
      );

      const discardBtn = el(
        "button",
        "btn-ghost workspace-dirty-action-btn is-danger",
        "Discard"
      );
      discardBtn.type = "button";
      discardBtn.setAttribute(
        "data-tooltip",
        "Discard uncommitted edits & untracked files (asks confirmation)"
      );

      const confirmWrap = el("span", "workspace-dirty-confirm hidden");
      const confirmDiscardBtn = el(
        "button",
        "btn-secondary workspace-dirty-action-btn is-danger",
        "Confirm Discard"
      );
      confirmDiscardBtn.type = "button";
      const cancelDiscardBtn = el("button", "btn-ghost workspace-dirty-action-btn", "Cancel");
      cancelDiscardBtn.type = "button";
      confirmWrap.appendChild(confirmDiscardBtn);
      confirmWrap.appendChild(cancelDiscardBtn);

      const runGitAction = async (actionName) => {
        stashBtn.disabled = true;
        discardBtn.disabled = true;
        confirmDiscardBtn.disabled = true;
        showNote(actionName === "stash" ? "Stashing changes…" : "Discarding changes…");
        try {
          const resp = await fetch(
            `/api/projects/${encodeURIComponent(safeProject)}/git/${actionName}`,
            { method: "POST", headers: { Accept: "application/json" } }
          );
          const payload = await resp.json().catch(() => ({}));
          if (!resp.ok) {
            throw new Error(payload.detail || `Git ${actionName} failed (HTTP ${resp.status})`);
          }
          if (state && state.expandedDirtyProjects) {
            state.expandedDirtyProjects.delete(safeProject);
          }
          showNote(payload.message || `Repo cleaned via ${actionName}.`);
          if (typeof refreshDashboard === "function") {
            void refreshDashboard();
          }
        } catch (err) {
          showNote(err && err.message ? err.message : `Git ${actionName} failed.`, true);
        } finally {
          stashBtn.disabled = false;
          discardBtn.disabled = false;
          confirmDiscardBtn.disabled = false;
          confirmWrap.classList.add("hidden");
          discardBtn.classList.remove("hidden");
        }
      };

      stashBtn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") event.stopPropagation();
        void runGitAction("stash");
      });
      discardBtn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") event.stopPropagation();
        discardBtn.classList.add("hidden");
        confirmWrap.classList.remove("hidden");
      });
      cancelDiscardBtn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") event.stopPropagation();
        confirmWrap.classList.add("hidden");
        discardBtn.classList.remove("hidden");
      });
      confirmDiscardBtn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") event.stopPropagation();
        void runGitAction("discard");
      });

      actions.appendChild(diffBtn);
      actions.appendChild(stashBtn);
      actions.appendChild(discardBtn);
      actions.appendChild(confirmWrap);
      topRow.appendChild(actions);
      panel.appendChild(topRow);
      panel.appendChild(statusNoteEl);
    } else {
      panel.appendChild(headerEl);
    }

    if (dirtyFiles.length === 0) {
      panel.appendChild(
        el("div", "workspace-dirty-empty", "File-level details unavailable.")
      );
      if (diffPreviewEl) panel.appendChild(diffPreviewEl);
      return panel;
    }

    const visibleEntries = dirtyFiles.slice(0, UI_MAX_DIRTY_FILES);
    const ul = el("ul", "workspace-dirty-list");
    for (const entry of visibleEntries) {
      const li = el("li", "workspace-dirty-item");
      const statusEl = el(
        "span",
        `workspace-dirty-status ${dirtyStatusToneClass(entry.status)}`,
        entry.status
      );
      const pathEl = el("span", "workspace-dirty-path", entry.path);
      li.appendChild(statusEl);
      li.appendChild(pathEl);
      ul.appendChild(li);
    }
    panel.appendChild(ul);

    const remaining = Math.max(0, dirtyCount - visibleEntries.length);
    if (remaining > 0) {
      panel.appendChild(el("div", "workspace-dirty-more", `… +${remaining} more`));
    }
    if (diffPreviewEl) {
      panel.appendChild(diffPreviewEl);
    }

    return panel;
  }

  const WORKSPACE_BOARD_DOC_ORDER = [
    "SPEC.md",
    "DESIGN.md",
    "DEV_HANDOFF.md",
    "QA_REPORT.md",
    "UI_GRADE.md",
  ];

  function isWorkspaceScreenshotPath(rawPath) {
    const lower = String(rawPath || "").trim().toLowerCase();
    return (
      lower.startsWith("screenshots/") ||
      lower.endsWith(".png") ||
      lower.endsWith(".jpg") ||
      lower.endsWith(".jpeg") ||
      lower.endsWith(".webp")
    );
  }

  function isWorkspaceDotfilePath(rawPath) {
    const normalized = String(rawPath || "").trim();
    if (!normalized) {
      return true;
    }
    return normalized.split("/").some((segment) => segment.startsWith("."));
  }

  function classifyWorkspaceBoardFiles(files) {
    const foundDocs = new Set();
    let screenshotsCount = 0;
    const list = Array.isArray(files) ? files : [];
    for (const rawFile of list) {
      const text = String(rawFile || "").trim();
      if (!text) {
        continue;
      }
      if (isWorkspaceDotfilePath(text)) {
        continue;
      }
      if (isWorkspaceScreenshotPath(text)) {
        screenshotsCount += 1;
        continue;
      }
      const target = resolveBoardArtifactTarget(text);
      if (target && target.filename) {
        foundDocs.add(target.filename);
      }
    }
    const docs = WORKSPACE_BOARD_DOC_ORDER.filter((doc) => foundDocs.has(doc));
    return { docs, screenshotsCount };
  }

  function appendWorkspaceBoardChips(container, boardFiles, projectName) {
    const { docs, screenshotsCount } = classifyWorkspaceBoardFiles(boardFiles);
    if (docs.length === 0 && screenshotsCount === 0) {
      container.appendChild(el("span", "panel-meta", "None"));
      return;
    }
    for (const docName of docs) {
      const chip = createArtifactJumpToken(docName, { project: projectName });
      chip.classList.add("board-doc-chip");
      container.appendChild(chip);
    }
    if (screenshotsCount > 0) {
      container.appendChild(
        el(
          "span",
          "board-screenshots-count mono",
          `${screenshotsCount} screenshot${screenshotsCount === 1 ? "" : "s"}`
        )
      );
    }
  }

  function computeProjectTicketCounts(projectName, ticketsPayload) {
    if (
      !projectName ||
      !ticketsPayload ||
      ticketsPayload.status === "unavailable" ||
      !Array.isArray(ticketsPayload.tickets)
    ) {
      return null;
    }
    let open = 0;
    let inProgress = 0;
    let inReview = 0;
    let blocked = 0;
    let done = 0;
    let total = 0;
    for (const ticket of ticketsPayload.tickets) {
      if (!ticket || ticket.project !== projectName) {
        continue;
      }
      total += 1;
      if (ticket.status === "open") {
        open += 1;
      } else if (ticket.status === "in_progress") {
        inProgress += 1;
      } else if (ticket.status === "in_review") {
        inReview += 1;
      } else if (ticket.status === "blocked") {
        blocked += 1;
      } else if (ticket.status === "done") {
        done += 1;
      }
    }
    return {
      open,
      in_progress: inProgress,
      in_review: inReview,
      active: inProgress + inReview,
      blocked,
      done,
      total,
    };
  }

  function buildWorkspaceTicketStatsRow(projectKey, ticketsPayload) {
    const counts = computeProjectTicketCounts(projectKey, ticketsPayload);
    if (!counts) {
      return null;
    }
    const row = el("div", "workspace-ticket-stats mono");

    const openBtn = el(
      "button",
      "workspace-ticket-link workspace-ticket-open",
      `${counts.open} open`
    );
    openBtn.type = "button";
    openBtn.setAttribute("data-project", projectKey);
    openBtn.setAttribute("data-status", "open");
    const openTip = `View open tickets for ${projectKey} in Boss`;
    setCustomTooltip(openBtn, openTip, openTip);
    openBtn.addEventListener("click", (event) => {
      if (event && typeof event.stopPropagation === "function") {
        event.stopPropagation();
      }
      hideDarkTooltip();
      navigateToBossProjectFilter(projectKey, "open");
    });
    row.appendChild(openBtn);

    if (counts.active > 0) {
      row.appendChild(el("span", "workspace-ticket-sep", "·"));
      const activeStatus =
        counts.in_progress > 0 && counts.in_review === 0
          ? "in_progress"
          : counts.in_review > 0 && counts.in_progress === 0
            ? "in_review"
            : "";
      const activeBtn = el(
        "button",
        "workspace-ticket-link workspace-ticket-active",
        `${counts.active} active`
      );
      activeBtn.type = "button";
      activeBtn.setAttribute("data-project", projectKey);
      activeBtn.setAttribute("data-status", activeStatus);
      const activeTip = `View active tickets for ${projectKey} in Boss`;
      setCustomTooltip(activeBtn, activeTip, activeTip);
      activeBtn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") {
          event.stopPropagation();
        }
        hideDarkTooltip();
        navigateToBossProjectFilter(projectKey, activeStatus);
      });
      row.appendChild(activeBtn);
    }

    if (counts.blocked > 0) {
      row.appendChild(el("span", "workspace-ticket-sep", "·"));
      const blockedBtn = el(
        "button",
        "workspace-ticket-link workspace-ticket-blocked",
        `${counts.blocked} blocked`
      );
      blockedBtn.type = "button";
      blockedBtn.setAttribute("data-project", projectKey);
      blockedBtn.setAttribute("data-status", "blocked");
      const blockedTip = `View blocked tickets for ${projectKey} in Boss`;
      setCustomTooltip(blockedBtn, blockedTip, blockedTip);
      blockedBtn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") {
          event.stopPropagation();
        }
        hideDarkTooltip();
        navigateToBossProjectFilter(projectKey, "blocked");
      });
      row.appendChild(blockedBtn);
    }

    return row;
  }

  function isSafeHttpUrl(rawUrl) {
    if (typeof rawUrl !== "string") {
      return false;
    }
    const trimmed = rawUrl.trim();
    return /^https?:\/\//i.test(trimmed);
  }

  function isSafeProjectDownloadUrl(rawUrl) {
    return typeof rawUrl === "string" && rawUrl.startsWith("/api/projects/");
  }

  function formatProjectCrewStage(rawStage) {
    const cleaned = String(rawStage || "").trim();
    if (!cleaned) {
      return "Running";
    }
    const compact = formatCrewCompactStageLabel({
      status: "running",
      current_stage: cleaned,
    });
    if (compact && compact !== "Starting…") {
      return compact;
    }
    return cleaned
      .replace(/[_-]+/g, " ")
      .replace(/\b\w/g, (ch) => ch.toUpperCase());
  }

  function renderProjectModalLoading(projectName) {
    if (els.projectModalTitle) {
      els.projectModalTitle.textContent = projectName;
    }
    if (els.projectModalServiceBadge) {
      setBadge(els.projectModalServiceBadge, "Checking…", "neutral");
    }
    if (els.projectModalOpenApp) {
      els.projectModalOpenApp.classList.add("hidden");
      els.projectModalOpenApp.removeAttribute("href");
    }
    if (els.projectModalError) {
      clearNode(els.projectModalError);
      els.projectModalError.classList.add("hidden");
    }
    if (els.projectModalBody) {
      els.projectModalBody.classList.remove("hidden");
    }
    if (els.projectModalDescription) {
      els.projectModalDescription.textContent = "Loading project details…";
      els.projectModalDescription.classList.add("is-muted");
    }
    if (els.projectModalGitBody) {
      clearNode(els.projectModalGitBody);
      els.projectModalGitBody.appendChild(
        el("span", "project-modal-placeholder mono", "Checking repository…")
      );
    }
    if (els.projectModalTicketsBody) {
      clearNode(els.projectModalTicketsBody);
      els.projectModalTicketsBody.appendChild(
        el("span", "project-modal-placeholder mono", "Checking tickets…")
      );
    }
    if (els.projectModalCrewStrip) {
      clearNode(els.projectModalCrewStrip);
      els.projectModalCrewStrip.classList.add("hidden");
    }
    if (els.projectModalDesignChip) {
      const knownProject = findWorkspaceProjectRecord(projectName);
      applyDesignModeChip(
        els.projectModalDesignChip,
        (knownProject && knownProject.design_mode) || "pragmatic",
        (knownProject && knownProject.design_default_theme) || "dark"
      );
    }

    if (els.projectModalDownloadsBody) {
      clearNode(els.projectModalDownloadsBody);
      els.projectModalDownloadsBody.appendChild(
        el("p", "project-modal-downloads-empty", "Checking downloadable packages…")
      );
    }
  }

  function renderProjectModalError(projectName, message) {
    if (els.projectModalServiceBadge) {
      setBadge(els.projectModalServiceBadge, "Unavailable", "danger");
    }
    if (els.projectModalOpenApp) {
      els.projectModalOpenApp.classList.add("hidden");
      els.projectModalOpenApp.removeAttribute("href");
    }
    if (els.projectModalError) {
      clearNode(els.projectModalError);
      els.projectModalError.classList.remove("hidden");
      const textSpan = el(
        "span",
        "project-modal-error-text",
        message || "Failed to load project overview."
      );
      const retryBtn = el("button", "btn-secondary project-modal-retry-btn", "Retry");
      retryBtn.type = "button";
      retryBtn.addEventListener("click", () => {
        void fetchProjectOverview(projectName);
      });
      els.projectModalError.appendChild(textSpan);
      els.projectModalError.appendChild(retryBtn);
    }
    if (els.projectModalBody) {
      els.projectModalBody.classList.add("hidden");
    }
    if (els.projectModalDescription) {
      els.projectModalDescription.textContent = "Project details could not be loaded.";
      els.projectModalDescription.classList.add("is-muted");
    }
    if (els.projectModalGitBody) {
      clearNode(els.projectModalGitBody);
    }
    if (els.projectModalTicketsBody) {
      clearNode(els.projectModalTicketsBody);
    }
    if (els.projectModalCrewStrip) {
      clearNode(els.projectModalCrewStrip);
      els.projectModalCrewStrip.classList.add("hidden");
    }
    if (els.projectModalDesignChip) {
      const knownProject = findWorkspaceProjectRecord(projectName);
      applyDesignModeChip(
        els.projectModalDesignChip,
        (knownProject && knownProject.design_mode) || "pragmatic",
        (knownProject && knownProject.design_default_theme) || "dark"
      );
    }

    if (els.projectModalDownloadsBody) {
      clearNode(els.projectModalDownloadsBody);
    }
  }

  function renderProjectModalData(overview) {
    if (!overview) {
      return;
    }
    if (els.projectModalError) {
      clearNode(els.projectModalError);
      els.projectModalError.classList.add("hidden");
    }
    if (els.projectModalBody) {
      els.projectModalBody.classList.remove("hidden");
    }
    if (els.projectModalTitle) {
      els.projectModalTitle.textContent = overview.name || "—";
    }
    if (els.projectModalVersionBadge) {
      const ver = typeof overview.version === "string" ? overview.version.trim() : "";
      if (ver) {
        els.projectModalVersionBadge.textContent = ver;
        els.projectModalVersionBadge.classList.remove("hidden");
      } else {
        els.projectModalVersionBadge.textContent = "";
        els.projectModalVersionBadge.classList.add("hidden");
      }
    }

    renderProjectModalDocs(overview, "readme");

    const svc = overview.service || null;
    if (els.projectModalServiceBadge) {
      if (!svc) {
        setBadge(els.projectModalServiceBadge, "CLI", "neutral");
      } else if (svc.active) {
        const label = svc.port ? `Running :${svc.port}` : "Running";
        setBadge(els.projectModalServiceBadge, label, "ok");
      } else {
        setBadge(els.projectModalServiceBadge, "Stopped", "warn");
      }
    }

    if (els.projectModalOpenApp) {
      const liveUrl = svc && svc.active ? svc.lan_url || svc.local_url : null;
      if (liveUrl && isSafeHttpUrl(liveUrl)) {
        els.projectModalOpenApp.href = liveUrl;
        els.projectModalOpenApp.rel = "noopener noreferrer";
        els.projectModalOpenApp.target = "_blank";
        els.projectModalOpenApp.classList.remove("hidden");
        setCustomTooltip(
          els.projectModalOpenApp,
          `Open ${liveUrl} in new tab`,
          `Open ${overview.name} app at ${liveUrl}`
        );
      } else {
        els.projectModalOpenApp.classList.add("hidden");
        els.projectModalOpenApp.removeAttribute("href");
      }
    }

    if (els.projectModalDescription) {
      const desc = typeof overview.description === "string" ? overview.description.trim() : "";
      if (desc) {
        els.projectModalDescription.textContent = desc;
        els.projectModalDescription.classList.remove("is-muted");
      } else {
        els.projectModalDescription.textContent = "No project description found.";
        els.projectModalDescription.classList.add("is-muted");
      }
    }

    if (els.projectModalGitBody) {
      clearNode(els.projectModalGitBody);
      const git = overview.git || {};
      if (!git.is_git_repo) {
        els.projectModalGitBody.appendChild(
          el("div", "project-modal-meta-muted", "Not a Git repository")
        );
      } else {
        const topLine = el("div", "project-modal-git-line mono");
        const branchText = git.branch || "HEAD unborn";
        const branchEl = el("span", "project-modal-git-branch", branchText);
        setCustomTooltip(branchEl, branchText);
        topLine.appendChild(branchEl);
        topLine.appendChild(el("span", "project-modal-meta-sep", "·"));
        if (git.dirty) {
          const dirtyCount = Number(git.dirty_files_count) || 0;
          topLine.appendChild(
            el("span", "project-modal-git-status is-dirty", `Dirty (${dirtyCount})`)
          );
        } else {
          topLine.appendChild(el("span", "project-modal-git-status is-clean", "Clean"));
        }
        els.projectModalGitBody.appendChild(topLine);

        if (git.last_commit) {
          const commitLine = el("div", "project-modal-commit-line");
          commitLine.appendChild(
            el("span", "commit-sha mono", git.last_commit.short_sha || "")
          );
          const subj = el("span", "project-modal-commit-subject", git.last_commit.subject || "");
          if (git.last_commit.subject) {
            setCustomTooltip(subj, git.last_commit.subject);
          }
          commitLine.appendChild(subj);
          els.projectModalGitBody.appendChild(commitLine);
          if (git.last_commit.committed_at) {
            els.projectModalGitBody.appendChild(
              el(
                "div",
                "project-modal-meta-sub mono",
                formatTimestamp(git.last_commit.committed_at)
              )
            );
          }
        } else {
          els.projectModalGitBody.appendChild(
            el("div", "project-modal-meta-muted", "No commits yet")
          );
        }
      }
    }

    const tickets = overview.tickets || {};
    if (els.projectModalTicketsBody) {
      clearNode(els.projectModalTicketsBody);
      const done = Number(tickets.done) || 0;
      const open = Number(tickets.open) || 0;
      const inProgress = Number(tickets.in_progress) || 0;
      const inReview = Number(tickets.in_review) || 0;
      const blocked = Number(tickets.blocked) || 0;
      const active = inProgress + inReview;
      const total = Number(tickets.total) || done + open + active + blocked;

      const summaryParts = [`${done} Done`, `${open} Open`, `${active} Active`];
      if (blocked > 0) {
        summaryParts.push(`${blocked} Blocked`);
      }
      els.projectModalTicketsBody.appendChild(
        el("div", "project-modal-tickets-summary mono", summaryParts.join(" · "))
      );
      els.projectModalTicketsBody.appendChild(
        el(
          "div",
          "project-modal-meta-sub mono",
          total > 0 ? `${total} total ticket${total === 1 ? "" : "s"}` : "No tickets tracked yet"
        )
      );
    }

    if (els.projectModalCrewStrip) {
      clearNode(els.projectModalCrewStrip);
      const activeCrew = tickets.active_crew || null;
      if (activeCrew && activeCrew.ticket_key) {
        els.projectModalCrewStrip.classList.remove("hidden");
        const crewBtn = el("button", "project-modal-crew-btn");
        crewBtn.type = "button";
        crewBtn.setAttribute("data-ticket-key", activeCrew.ticket_key);
        const crewLeft = el("span", "project-modal-crew-left");
        const liveDot = el("span", "live-dot", "");
        liveDot.setAttribute("aria-hidden", "true");
        crewLeft.appendChild(liveDot);
        const actorLabel = activeCrew.crew_id ? `${activeCrew.crew_id} · ` : "Active Crew · ";
        crewLeft.appendChild(
          el("span", "project-modal-crew-ident mono", `${actorLabel}${activeCrew.ticket_key}`)
        );
        crewLeft.appendChild(
          el("span", "project-modal-crew-stage", formatProjectCrewStage(activeCrew.stage))
        );
        crewBtn.appendChild(crewLeft);
        crewBtn.appendChild(el("span", "project-modal-crew-cta", "Open in Boss →"));
        const crewTip = `Jump to ${activeCrew.ticket_key} in Boss tab`;
        setCustomTooltip(crewBtn, crewTip, crewTip);
        crewBtn.addEventListener("click", () => {
          closeProjectOverviewModal({ restoreFocus: false });
          void navigateToTicketKey(activeCrew.ticket_key);
        });
        els.projectModalCrewStrip.appendChild(crewBtn);
      } else {
        els.projectModalCrewStrip.classList.add("hidden");
      }
    }

    if (els.projectModalDesignChip) {
      applyDesignModeChip(
        els.projectModalDesignChip,
        overview.design_mode || "pragmatic",
        overview.design_default_theme || "dark"
      );
    }

    if (els.projectModalDownloadsBody) {
      clearNode(els.projectModalDownloadsBody);
      const downloads = Array.isArray(overview.downloads) ? overview.downloads : [];
      if (downloads.length === 0) {
        els.projectModalDownloadsBody.appendChild(
          el("p", "project-modal-downloads-empty", "No downloadable packages")
        );
      } else {
        const ul = el("ul", "project-downloads-list");
        for (const item of downloads) {
          if (!item || !isSafeProjectDownloadUrl(item.download_url)) {
            continue;
          }
          const li = el("li", "project-download-row");
          const info = el("div", "project-download-info");
          info.appendChild(el("span", "project-download-name mono", item.filename || item.id));
          info.appendChild(
            el(
              "span",
              "project-download-meta mono",
              `${item.label || "Package"} · ${formatBytes(item.size_bytes)}`
            )
          );
          li.appendChild(info);

          const link = el("a", "btn-secondary project-download-link", "Download");
          link.href = item.download_url;
          if (item.filename) {
            link.setAttribute("download", item.filename);
          }
          setCustomTooltip(
            link,
            `Download ${item.filename || "package"}`,
            `Download ${item.filename || "package"}`
          );
          li.appendChild(link);
          ul.appendChild(li);
        }
        if (ul.childNodes.length === 0) {
          els.projectModalDownloadsBody.appendChild(
            el("p", "project-modal-downloads-empty", "No downloadable packages")
          );
        } else {
          els.projectModalDownloadsBody.appendChild(ul);
        }
      }
    }

    if (els.projectModalArchiveSection && els.projectModalArchiveActions) {
      clearNode(els.projectModalArchiveActions);
      els.projectModalArchiveSection.classList.remove("hidden");
      const isProtected = Boolean(overview.protected);
      const hasActiveCrew = Boolean(tickets.active_crew && tickets.active_crew.ticket_key);
      if (isProtected) {
        const badge = el("span", "badge badge-neutral", "Protected");
        setCustomTooltip(badge, "Core Nostromo infrastructure cannot be archived");
        els.projectModalArchiveActions.appendChild(badge);
      } else {
        const renderArchiveIdle = () => {
          clearNode(els.projectModalArchiveActions);
          const archBtn = el("button", "btn-secondary", "Archive Project");
          archBtn.type = "button";
          archBtn.disabled = hasActiveCrew;
          if (hasActiveCrew) {
            setCustomTooltip(archBtn, "Cannot archive while an active crew is running on this project");
          }
          archBtn.addEventListener("click", () => {
            clearNode(els.projectModalArchiveActions);
            const confirmBtn = el("button", "btn-danger-outline", "Confirm Archive");
            confirmBtn.type = "button";
            const cancelBtn = el("button", "btn-ghost", "Cancel");
            cancelBtn.type = "button";
            cancelBtn.addEventListener("click", renderArchiveIdle);
            confirmBtn.addEventListener("click", async () => {
              confirmBtn.disabled = true;
              confirmBtn.textContent = "Archiving…";
              try {
                const resp = await fetch(
                  `/api/projects/${encodeURIComponent(overview.name)}/archive`,
                  { method: "POST", headers: { Accept: "application/json" } }
                );
                if (!resp.ok) {
                  const err = await resp.json().catch(() => null);
                  throw new Error((err && err.detail) || `Archive failed (HTTP ${resp.status})`);
                }
                closeProjectOverviewModal({ restoreFocus: false });
                void fetchArchivedProjectsCount();
                if (typeof refreshAll === "function") {
                  void refreshAll({ quiet: true });
                }
              } catch (err) {
                setNotice(
                  els.projectModalError,
                  err && err.message ? err.message : "Failed to archive project.",
                  true
                );
                renderArchiveIdle();
              }
            });
            els.projectModalArchiveActions.appendChild(confirmBtn);
            els.projectModalArchiveActions.appendChild(cancelBtn);
          });
          els.projectModalArchiveActions.appendChild(archBtn);
        };
        renderArchiveIdle();
      }
    }
  }

  async function fetchArchivedProjectsCount() {
    if (!els.archivedProjectsBtn) return [];
    try {
      const resp = await fetch("/api/projects/archived", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!resp.ok) return [];
      const data = await resp.json();
      const items = Array.isArray(data && data.projects) ? data.projects : [];
      els.archivedProjectsBtn.textContent = `Archived (${items.length})`;
      if (els.archivedProjectsCountBadge) {
        els.archivedProjectsCountBadge.textContent = String(items.length);
      }
      return items;
    } catch {
      return [];
    }
  }

  function renderArchivedProjectsList(items) {
    if (!els.archivedProjectsList) return;
    clearNode(els.archivedProjectsList);
    if (!Array.isArray(items) || items.length === 0) {
      els.archivedProjectsList.appendChild(
        el("div", "empty-state", "No archived workspace projects.")
      );
      return;
    }
    for (const item of items) {
      const card = el("div", "archived-project-card");
      const top = el("div", "archived-project-top");
      const ident = el("div", "archived-project-ident");
      ident.appendChild(el("span", "archived-project-name mono", item.name));
      if (item.had_service) {
        ident.appendChild(el("span", "badge badge-info", "Service"));
      }
      if (item.had_data_dir) {
        ident.appendChild(el("span", "badge badge-neutral", "Data"));
      }
      top.appendChild(ident);

      const actions = el("div", "archived-project-actions");
      const restoreBtn = el("button", "btn-secondary", "Restore");
      restoreBtn.type = "button";
      restoreBtn.addEventListener("click", async () => {
        restoreBtn.disabled = true;
        restoreBtn.textContent = "Restoring…";
        setNotice(els.archivedProjectsError, null);
        try {
          const resp = await fetch(`/api/projects/${encodeURIComponent(item.name)}/restore`, {
            method: "POST",
            headers: { "Content-Type": "application/json", Accept: "application/json" },
            body: JSON.stringify({ restart_service: true }),
          });
          if (!resp.ok) {
            const err = await resp.json().catch(() => null);
            throw new Error((err && err.detail) || `Restore failed (HTTP ${resp.status})`);
          }
          const updated = await fetchArchivedProjectsCount();
          renderArchivedProjectsList(updated);
          if (typeof refreshAll === "function") {
            void refreshAll({ quiet: true });
          }
        } catch (err) {
          setNotice(
            els.archivedProjectsError,
            err && err.message ? err.message : "Failed to restore project.",
            true
          );
          restoreBtn.disabled = false;
          restoreBtn.textContent = "Restore";
        }
      });

      const delBtn = el("button", "btn-danger-outline", "Delete Permanently");
      delBtn.type = "button";
      actions.appendChild(restoreBtn);
      actions.appendChild(delBtn);
      top.appendChild(actions);
      card.appendChild(top);

      const metaParts = [
        `Archived ${formatTimestamp(item.archived_at)}`,
        formatBytes(item.size_bytes || 0),
      ];
      if (item.last_commit_sha) {
        metaParts.push(`${item.last_commit_sha}${item.last_commit_subject ? ` ${item.last_commit_subject}` : ""}`);
      }
      card.appendChild(el("div", "archived-project-meta mono", metaParts.join(" · ")));

      const confirmWrap = el("div", "archive-delete-confirm-box hidden");
      const input = el("textarea", "archive-delete-input");
      input.rows = 1;
      input.placeholder = `Type "${item.name}" to confirm`;
      input.setAttribute("aria-label", `Type ${item.name} to confirm permanent delete`);
      const confirmDelBtn = el("button", "btn-danger-outline", "Confirm Permanent Delete");
      confirmDelBtn.type = "button";
      confirmDelBtn.disabled = true;
      const cancelDelBtn = el("button", "btn-ghost", "Cancel");
      cancelDelBtn.type = "button";

      input.addEventListener("input", () => {
        confirmDelBtn.disabled = input.value.trim() !== item.name;
      });
      cancelDelBtn.addEventListener("click", () => {
        input.value = "";
        confirmDelBtn.disabled = true;
        confirmWrap.classList.add("hidden");
      });
      delBtn.addEventListener("click", () => {
        confirmWrap.classList.toggle("hidden");
        if (!confirmWrap.classList.contains("hidden") && typeof input.focus === "function") {
          input.focus();
        }
      });
      confirmDelBtn.addEventListener("click", async () => {
        confirmDelBtn.disabled = true;
        confirmDelBtn.textContent = "Deleting…";
        setNotice(els.archivedProjectsError, null);
        try {
          const resp = await fetch(`/api/projects/${encodeURIComponent(item.name)}/archive`, {
            method: "DELETE",
            headers: { "Content-Type": "application/json", Accept: "application/json" },
            body: JSON.stringify({ confirm_name: input.value.trim() }),
          });
          if (!resp.ok) {
            const err = await resp.json().catch(() => null);
            throw new Error((err && err.detail) || `Delete failed (HTTP ${resp.status})`);
          }
          const updated = await fetchArchivedProjectsCount();
          renderArchivedProjectsList(updated);
        } catch (err) {
          setNotice(
            els.archivedProjectsError,
            err && err.message ? err.message : "Failed to permanently delete project.",
            true
          );
          confirmDelBtn.disabled = false;
          confirmDelBtn.textContent = "Confirm Permanent Delete";
        }
      });

      confirmWrap.appendChild(input);
      confirmWrap.appendChild(confirmDelBtn);
      confirmWrap.appendChild(cancelDelBtn);
      card.appendChild(confirmWrap);
      els.archivedProjectsList.appendChild(card);
    }
  }

  function closeArchivedProjectsModal({ restoreFocus = true, fromPopstate = false } = {}) {
    if (!els.archivedProjectsBackdrop) return;
    const prevTrigger = state.archivedProjectsTriggerEl;
    state.archivedProjectsModalOpen = false;
    state.archivedProjectsTriggerEl = null;
    els.archivedProjectsBackdrop.classList.add("hidden");
    els.archivedProjectsBackdrop.setAttribute("aria-hidden", "true");
    setNotice(els.archivedProjectsError, null);
    if (state.archivedProjectsHistoryPushed) {
      state.archivedProjectsHistoryPushed = false;
      if (
        !fromPopstate &&
        typeof window !== "undefined" &&
        window.history &&
        window.history.state &&
        typeof window.history.state === "object" &&
        window.history.state.__hqArchivedProjectsModal &&
        typeof window.history.back === "function"
      ) {
        state.ignoringOverlayPopstate = true;
        try {
          window.history.back();
        } catch (_backErr) {
          state.ignoringOverlayPopstate = false;
        }
      }
    }
    if (
      restoreFocus &&
      prevTrigger &&
      prevTrigger.isConnected !== false &&
      typeof prevTrigger.focus === "function"
    ) {
      prevTrigger.focus();
    }
  }

  async function openArchivedProjectsModal(triggerEl = null) {
    if (!els.archivedProjectsBackdrop) return;
    hideDarkTooltip();
    state.archivedProjectsModalOpen = true;
    state.archivedProjectsTriggerEl =
      triggerEl || document.activeElement || els.archivedProjectsBtn || null;
    if (
      !state.archivedProjectsHistoryPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.pushState === "function"
    ) {
      try {
        const prevState =
          window.history.state && typeof window.history.state === "object"
            ? window.history.state
            : {};
        window.history.pushState({ ...prevState, __hqArchivedProjectsModal: true }, "");
        state.archivedProjectsHistoryPushed = true;
      } catch (_histErr) {
        state.archivedProjectsHistoryPushed = false;
      }
    }
    setNotice(els.archivedProjectsError, null);
    els.archivedProjectsBackdrop.classList.remove("hidden");
    els.archivedProjectsBackdrop.setAttribute("aria-hidden", "false");
    if (els.archivedProjectsModal && typeof els.archivedProjectsModal.focus === "function") {
      els.archivedProjectsModal.focus();
    }
    const items = await fetchArchivedProjectsCount();
    renderArchivedProjectsList(items);
  }

  async function fetchProjectOverview(projectName) {
    state.projectModalRequestSeq += 1;
    const reqSeq = state.projectModalRequestSeq;
    state.projectModalLoading = true;
    state.projectModalError = null;
    renderProjectModalLoading(projectName);

    try {
      const response = await fetch(`/api/projects/${encodeURIComponent(projectName)}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        let detail = `HTTP ${response.status}`;
        try {
          const errPayload = await response.json();
          if (errPayload && typeof errPayload.detail === "string" && errPayload.detail.trim()) {
            detail = errPayload.detail.trim();
          }
        } catch (_parseErr) {
          // Ignore non-JSON error payloads
        }
        throw new Error(detail);
      }
      const data = await response.json();
      if (reqSeq !== state.projectModalRequestSeq || !state.projectModalOpen) {
        return;
      }
      state.projectModalLoading = false;
      state.projectModalData = data;
      renderProjectModalData(data);
    } catch (err) {
      if (reqSeq !== state.projectModalRequestSeq || !state.projectModalOpen) {
        return;
      }
      state.projectModalLoading = false;
      const message = err instanceof Error ? err.message : "Failed to load project overview.";
      state.projectModalError = message;
      renderProjectModalError(projectName, message);
    }
  }

  function syncModalBodyLock() {
    if (document.body && document.body.classList) {
      const anyOpen = Boolean(state.projectModalOpen || state.bossDialogueModalOpen);
      document.body.classList.toggle("has-open-modal", anyOpen);
    }
  }

  function openProjectOverviewModal(projectName, triggerEl = null) {
    const trimmed = String(projectName || "").trim();
    if (!trimmed || !els.projectOverviewBackdrop || !els.projectOverviewModal) {
      return;
    }
    hideDarkTooltip();
    state.projectModalOpen = true;
    state.projectModalProject = trimmed;
    state.projectModalData = null;
    state.projectModalError = null;
    state.projectModalTriggerEl = triggerEl || document.activeElement || null;

    if (
      !state.projectModalHistoryPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.pushState === "function"
    ) {
      try {
        const prevState =
          window.history.state && typeof window.history.state === "object"
            ? window.history.state
            : {};
        window.history.pushState({ ...prevState, __hqProjectModal: true }, "");
        state.projectModalHistoryPushed = true;
      } catch (_histErr) {
        state.projectModalHistoryPushed = false;
      }
    }

    els.projectOverviewBackdrop.classList.remove("hidden");
    els.projectOverviewBackdrop.setAttribute("aria-hidden", "false");
    syncModalBodyLock();

    if (els.projectModalClose && typeof els.projectModalClose.focus === "function") {
      els.projectModalClose.focus();
    } else if (typeof els.projectOverviewModal.focus === "function") {
      els.projectOverviewModal.focus();
    }

    void fetchProjectOverview(trimmed);
    if (typeof refreshProjectSecurityAudit === "function") {
      void refreshProjectSecurityAudit(trimmed, { resetReport: true });
    }
    if (typeof updateUberContextPill === "function") {
      updateUberContextPill();
    }
  }

  function closeProjectOverviewModal({ restoreFocus = true, fromPopstate = false } = {}) {
    if (!state.projectModalOpen) {
      return;
    }
    const projectToRestore = state.projectModalProject;
    const prevTrigger = state.projectModalTriggerEl;

    state.projectModalOpen = false;
    state.projectModalProject = null;
    if (typeof stopProjectSecurityAuditPoll === "function") {
      stopProjectSecurityAuditPoll();
    }
    state.projectModalLoading = false;
    state.projectModalError = null;
    state.projectModalRequestSeq += 1;
    state.projectModalTriggerEl = null;

    if (state.projectModalHistoryPushed) {
      state.projectModalHistoryPushed = false;
      if (
        !fromPopstate &&
        typeof window !== "undefined" &&
        window.history &&
        window.history.state &&
        typeof window.history.state === "object" &&
        window.history.state.__hqProjectModal
      ) {
        if (typeof window.history.back === "function") {
          state.ignoringOverlayPopstate = true;
          try {
            window.history.back();
          } catch (_backErr) {
            state.ignoringOverlayPopstate = false;
          }
        }
      }
    }

    hideDarkTooltip();
    if (els.projectOverviewBackdrop) {
      els.projectOverviewBackdrop.classList.add("hidden");
      els.projectOverviewBackdrop.setAttribute("aria-hidden", "true");
    }
    syncModalBodyLock();
    if (typeof updateUberContextPill === "function") {
      updateUberContextPill();
    }

    if (restoreFocus) {
      if (
        prevTrigger &&
        prevTrigger.isConnected !== false &&
        typeof prevTrigger.focus === "function"
      ) {
        prevTrigger.focus();
      } else if (
        projectToRestore &&
        els.workspacesBody &&
        typeof els.workspacesBody.querySelectorAll === "function"
      ) {
        const cards = els.workspacesBody.querySelectorAll(".workspace-card");
        for (const card of cards) {
          if (
            card &&
            typeof card.getAttribute === "function" &&
            card.getAttribute("data-project") === projectToRestore &&
            typeof card.focus === "function"
          ) {
            card.focus();
            break;
          }
        }
      }
    }
  }

  function renderWorkspaces(workspaces) {
    state.latestWorkspaces = workspaces;
    const statusInfo = collectorStatusMeta(workspaces.status);
    setBadge(els.workspacesStatusBadge, statusInfo.label, statusInfo.variant);
    els.workspacesSummary.textContent = `${workspaces.total_projects} projects · ${workspaces.dirty_projects} dirty`;
    if (els.archivedProjectsBtn && typeof workspaces.archived_count === "number") {
      els.archivedProjectsBtn.textContent = `Archived (${workspaces.archived_count})`;
    }
    setNotice(els.workspacesNotice, workspaces.error, workspaces.status === "unavailable");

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

    if (!workspaces.projects || workspaces.projects.length === 0) {
      const empty = el("div", "empty-state");
      empty.appendChild(el("span", "badge badge-neutral", "Empty"));
      empty.appendChild(
        el("span", "empty-state-title", "No workspace project directories found.")
      );
      swapChildren(els.workspacesBody, empty);
      return;
    }

    const list = el("div", "workspace-list");
    for (let projectIndex = 0; projectIndex < workspaces.projects.length; projectIndex += 1) {
      const project = workspaces.projects[projectIndex];
      const projectKey = String(project.name || "");
      const rawDirtyCount = Number(project.dirty_files_count);
      const dirtyCount =
        Number.isFinite(rawDirtyCount) && rawDirtyCount > 0 ? Math.floor(rawDirtyCount) : 0;
      const isInteractiveDirty = Boolean(project.is_git_repo && project.dirty && dirtyCount > 0);
      if (!isInteractiveDirty && projectKey && state.workspaceDirtyExpanded[projectKey]) {
        delete state.workspaceDirtyExpanded[projectKey];
      }

      const card = el("article", "workspace-card is-interactive");
      card.setAttribute("role", "button");
      card.setAttribute("tabindex", "0");
      card.setAttribute("data-project", projectKey);
      card.setAttribute("aria-label", `Inspect ${projectKey} project overview`);
      card.addEventListener("click", () => {
        openProjectOverviewModal(projectKey, card);
      });
      card.addEventListener("keydown", (event) => {
        if (!event || event.target !== card) {
          return;
        }
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          openProjectOverviewModal(projectKey, card);
        }
      });

      const top = el("div", "workspace-top");
      const nameWrap = el("div", "workspace-name-wrap");
      nameWrap.appendChild(el("div", "workspace-name mono", project.name));
      const cue = el("span", "workspace-card-cue", "›");
      cue.setAttribute("aria-hidden", "true");
      nameWrap.appendChild(cue);
      top.appendChild(nameWrap);

      const badges = el("div", "workspace-badges");
      let dirtyPanel = null;
      if (project.is_git_repo) {
        const branchLabel = project.branch ? project.branch : "HEAD unborn";
        const branchBadge = el("span", "badge badge-info mono", branchLabel);
        if (project.branch) {
          setCustomTooltip(branchBadge, project.branch);
        }
        badges.appendChild(branchBadge);
        if (isInteractiveDirty) {
          const dirtyFiles = normalizeDirtyFiles(project);
          const panelId = `workspace-dirty-panel-${projectIndex}`;
          const isExpanded = Boolean(projectKey && state.workspaceDirtyExpanded[projectKey]);
          const dirtyBtn = el(
            "button",
            isExpanded
              ? "badge badge-warn dirty-pill-btn is-expanded"
              : "badge badge-warn dirty-pill-btn"
          );
          dirtyBtn.type = "button";
          dirtyBtn.setAttribute("aria-expanded", isExpanded ? "true" : "false");
          dirtyBtn.setAttribute("aria-controls", panelId);
          dirtyBtn.appendChild(el("span", "dirty-pill-label", `Dirty (${dirtyCount})`));
          const chevron = el("span", "dirty-pill-chevron", isExpanded ? "▾" : "▸");
          chevron.setAttribute("aria-hidden", "true");
          dirtyBtn.appendChild(chevron);
          setCustomTooltip(
            dirtyBtn,
            buildDirtyPillTooltip(dirtyCount, dirtyFiles, isExpanded),
            buildDirtyPillAriaLabel(dirtyCount, isExpanded)
          );
          dirtyPanel = buildWorkspaceDirtyPanel(
            panelId,
            dirtyCount,
            dirtyFiles,
            isExpanded,
            project.name
          );
          dirtyPanel.addEventListener("click", (event) => {
            if (event && typeof event.stopPropagation === "function") {
              event.stopPropagation();
            }
          });
          dirtyBtn.addEventListener("click", (event) => {
            if (event && typeof event.stopPropagation === "function") {
              event.stopPropagation();
            }
            const nextExpanded = dirtyBtn.getAttribute("aria-expanded") !== "true";
            if (projectKey) {
              if (nextExpanded) {
                state.workspaceDirtyExpanded[projectKey] = true;
              } else {
                delete state.workspaceDirtyExpanded[projectKey];
              }
            }
            dirtyBtn.setAttribute("aria-expanded", nextExpanded ? "true" : "false");
            dirtyBtn.classList.toggle("is-expanded", nextExpanded);
            chevron.textContent = nextExpanded ? "▾" : "▸";
            dirtyPanel.classList.toggle("hidden", !nextExpanded);
            hideDarkTooltip();
            setCustomTooltip(
              dirtyBtn,
              buildDirtyPillTooltip(dirtyCount, dirtyFiles, nextExpanded),
              buildDirtyPillAriaLabel(dirtyCount, nextExpanded)
            );
          });
          badges.appendChild(dirtyBtn);
        } else if (project.dirty) {
          badges.appendChild(el("span", "badge badge-warn", `Dirty (${dirtyCount})`));
        } else {
          badges.appendChild(el("span", "badge badge-ok", "Clean"));
        }
      } else {
        badges.appendChild(el("span", "badge badge-neutral", "Non-Git"));
      }
      top.appendChild(badges);
      card.appendChild(top);

      const commitEl = el("div", "workspace-commit");
      if (project.last_commit) {
        const subjectLine = el("div", "commit-subject-line");
        subjectLine.appendChild(
          el("span", "commit-sha mono", project.last_commit.sha.slice(0, 7))
        );
        const subjectSpan = el("span", "commit-subject-text", project.last_commit.subject);
        setCustomTooltip(subjectSpan, project.last_commit.subject);
        subjectLine.appendChild(subjectSpan);
        commitEl.appendChild(subjectLine);
        commitEl.appendChild(
          el(
            "span",
            "commit-meta mono",
            `${formatTimestamp(project.last_commit.timestamp)} · ${project.last_commit.author}`
          )
        );
      } else if (project.is_git_repo) {
        commitEl.textContent = "No commits yet in this repository.";
      } else {
        commitEl.textContent = "Not initialized as a Git repository.";
      }
      card.appendChild(commitEl);

      const ticketStatsRow = buildWorkspaceTicketStatsRow(projectKey, state.latestTickets);
      if (ticketStatsRow) {
        card.appendChild(ticketStatsRow);
      }

      const boardFiles = Array.isArray(project.agent_board_files)
        ? project.agent_board_files
        : [];
      const boardRow = el("div", "board-files-row");
      if (boardFiles.length >= 3) {
        const details = el("details", "board-files-disclosure");
        if (state.workspaceBoardExpanded[project.name]) {
          details.open = true;
        }
        details.addEventListener("toggle", () => {
          state.workspaceBoardExpanded[project.name] = details.open;
        });
        const summary = el("summary", "board-files-summary");
        summary.addEventListener("click", (event) => {
          if (event && typeof event.stopPropagation === "function") {
            event.stopPropagation();
          }
        });
        summary.appendChild(el("span", "board-label", ".agent-board:"));
        summary.appendChild(el("span", "mono", summarizeBoardFiles(boardFiles)));
        details.appendChild(summary);
        const docsPanel = el("div", "board-files-list board-docs-panel");
        appendWorkspaceBoardChips(docsPanel, boardFiles, projectKey);
        details.appendChild(docsPanel);
        boardRow.appendChild(details);
      } else {
        boardRow.appendChild(el("span", "board-label", ".agent-board:"));
        if (boardFiles.length > 0) {
          const inlineDocs = el("div", "board-docs-inline");
          appendWorkspaceBoardChips(inlineDocs, boardFiles, projectKey);
          boardRow.appendChild(inlineDocs);
        } else {
          boardRow.appendChild(el("span", "panel-meta", "None"));
        }
      }
      const bottomRow = el("div", "workspace-bottom-row");
      bottomRow.appendChild(boardRow);

      const designStrip = el("div", "workspace-design-strip");
      const designChip = el("span", "ds-mode-chip");
      applyDesignModeChip(
        designChip,
        project.design_mode || "pragmatic",
        project.design_default_theme || "dark"
      );
      designStrip.appendChild(designChip);
      const studioBtn = el("button", "btn-ghost workspace-design-btn", "Design Studio");
      studioBtn.type = "button";
      studioBtn.setAttribute("data-ds-launch-project", projectKey);
      setCustomTooltip(
        studioBtn,
        `Configure design mode & BRAND.md for ${projectKey}`,
        `Open Design Studio for ${projectKey}`
      );
      studioBtn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") {
          event.stopPropagation();
        }
        openDesignStudioModal(projectKey, studioBtn);
      });
      designStrip.appendChild(studioBtn);
      bottomRow.appendChild(designStrip);
      card.appendChild(bottomRow);

      if (dirtyPanel) {
        card.appendChild(dirtyPanel);
      }

      list.appendChild(card);
    }

    swapChildren(els.workspacesBody, list);

    const uiDesignerPanel = document.getElementById("panel-tab-ui-designer");
    if (
      uiDesignerPanel &&
      typeof findDesignDirectChildByClass === "function" &&
      typeof syncUiDesignerStudioLauncher === "function"
    ) {
      const subviewBar = findDesignDirectChildByClass(uiDesignerPanel, "agent-subview-bar");
      if (subviewBar) {
        syncUiDesignerStudioLauncher(subviewBar);
      }
    }
  }

  function syncSelectOptions(selectEl, values, defaultLabel, currentValue) {
    clearNode(selectEl);
    const defaultOption = el("option", "", defaultLabel);
    defaultOption.value = "";
    selectEl.appendChild(defaultOption);

    const seen = new Set();
    for (const value of values) {
      if (!value || seen.has(value)) {
        continue;
      }
      seen.add(value);
      const opt = el("option", "", value);
      opt.value = value;
      selectEl.appendChild(opt);
    }

    if (currentValue && !seen.has(currentValue)) {
      const extra = el("option", "", currentValue);
      extra.value = currentValue;
      selectEl.appendChild(extra);
    }

    selectEl.value = currentValue;
  }

  function runStatusBadgeVariant(status) {
    const normalized = String(status || "").trim().toLowerCase();
    if (normalized === "ok" || normalized === "pass") {
      return "ok";
    }
    if (normalized === "fail" || normalized === "error") {
      return "danger";
    }
    return "neutral";
  }

  function parseStrictIsoTimestampMs(value) {
    if (typeof value !== "string") {
      return null;
    }
    const cleaned = value.trim();
    if (!cleaned || !/^\d{4}-\d{2}-\d{2}/.test(cleaned)) {
      return null;
    }
    const normalized =
      /^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}/.test(cleaned) &&
      !/[zZ]|[+-]\d{2}:?\d{2}$/.test(cleaned)
        ? `${cleaned.replace(/\s+/, "T")}Z`
        : cleaned;
    const ms = Date.parse(normalized);
    return Number.isFinite(ms) ? ms : null;
  }

  function getReferenceNowMs() {
    const generatedMs = parseStrictIsoTimestampMs(state.latestDashboardGeneratedAt);
    return generatedMs !== null ? generatedMs : Date.now();
  }

  function isWithin24hWindow(timestampMs, referenceNowMs) {
    if (timestampMs === null || !Number.isFinite(timestampMs)) {
      return false;
    }
    return (
      timestampMs >= referenceNowMs - TELEMETRY_WINDOW_24H_MS &&
      timestampMs <= referenceNowMs + TELEMETRY_FUTURE_SKEW_MS
    );
  }

  function formatRelativePastTime(isoString, referenceNowMs) {
    const tsMs = parseStrictIsoTimestampMs(isoString);
    if (tsMs === null) {
      return "—";
    }
    const deltaSeconds = Math.floor((referenceNowMs - tsMs) / 1000);
    if (deltaSeconds < 60) {
      return "just now";
    }
    const minutes = Math.floor(deltaSeconds / 60);
    if (minutes < 60) {
      return `${minutes}m ago`;
    }
    const hours = Math.floor(minutes / 60);
    if (hours < 24) {
      return `${hours}h ago`;
    }
    const days = Math.floor(hours / 24);
    return `${days}d ago`;
  }

  function setKpiSubSegments(node, segments) {
    if (!node) {
      return;
    }
    clearNode(node);
    if (typeof document.createTextNode !== "function" || typeof node.appendChild !== "function") {
      node.textContent = segments.join(" · ");
      return;
    }
    segments.forEach((segment, index) => {
      if (index > 0) {
        node.appendChild(document.createTextNode(" · "));
      }
      node.appendChild(el("span", "kpi-sub-chunk", segment));
    });
  }

  function resolveOverviewTelemetryMetrics(telemetry, referenceNowMs) {
    const data = telemetry && typeof telemetry === "object" ? telemetry : {};
    const runs = Array.isArray(data.runs) ? data.runs : [];
    const hasProp = (key) => Object.prototype.hasOwnProperty.call(data, key);

    let fallback = null;
    const ensureFallback = () => {
      if (fallback) {
        return fallback;
      }
      let runs24h = 0;
      let fails24h = 0;
      let qaPass = 0;
      let qaFail = 0;
      let uiPass = 0;
      let uiFail = 0;
      let cleanStreak = 0;
      let seenFail = false;
      let lastFailTs = null;
      let lastFailRole = null;
      const devByTicket = new Map();

      for (const run of runs) {
        const role = String(run?.role || "").trim().toLowerCase();
        const status = String(run?.status || "").trim().toLowerCase();
        const isFail = status === "fail" || status === "error";

        if (!seenFail) {
          if (isFail) {
            seenFail = true;
            lastFailTs = typeof run?.ts === "string" ? run.ts : "";
            lastFailRole = typeof run?.role === "string" ? run.role : null;
          } else {
            cleanStreak += 1;
          }
        }

        const runMs = parseStrictIsoTimestampMs(run?.ts);
        if (isWithin24hWindow(runMs, referenceNowMs)) {
          runs24h += 1;
          if (isFail) {
            fails24h += 1;
          }
        }

        if (role === "dev") {
          const match = TELEMETRY_TICKET_KEY_RE.exec(String(run?.notes || ""));
          if (match) {
            const key = match[0].toUpperCase();
            devByTicket.set(key, (devByTicket.get(key) || 0) + 1);
          }
        } else if (role === "qa") {
          if (status === "pass") {
            qaPass += 1;
          } else if (isFail) {
            qaFail += 1;
          }
        } else if (role === "ui-grader") {
          if (status === "pass") {
            uiPass += 1;
          } else if (isFail) {
            uiFail += 1;
          }
        }
      }

      let avgCycles = null;
      if (devByTicket.size > 0) {
        let totalDev = 0;
        for (const count of devByTicket.values()) {
          totalDev += count;
        }
        avgCycles = Math.round((totalDev / devByTicket.size) * 10) / 10;
      }

      const qaTotal = qaPass + qaFail;
      const uiTotal = uiPass + uiFail;
      const gatePass = qaPass + uiPass;
      const gateFail = qaFail + uiFail;
      const gateTotal = gatePass + gateFail;

      fallback = {
        runs24h,
        avgCycles,
        qaPassCount: qaPass,
        qaFailCount: qaFail,
        qaPassRatePercent: qaTotal > 0 ? Math.round((qaPass / qaTotal) * 1000) / 10 : null,
        uiPassCount: uiPass,
        uiFailCount: uiFail,
        uiPassRatePercent: uiTotal > 0 ? Math.round((uiPass / uiTotal) * 1000) / 10 : null,
        gatePassCount: gatePass,
        gateFailCount: gateFail,
        gatePassRatePercent: gateTotal > 0 ? Math.round((gatePass / gateTotal) * 1000) / 10 : null,
        fails24h,
        cleanStreak,
        lastFailTs,
        lastFailRole,
      };
      return fallback;
    };

    const readNonNegInt = (key, fallbackKey) => {
      if (hasProp(key) && typeof data[key] === "number" && Number.isFinite(data[key])) {
        return Math.max(0, Math.floor(data[key]));
      }
      return ensureFallback()[fallbackKey];
    };

    const readOptionalNumber = (key, fallbackKey) => {
      if (hasProp(key)) {
        return typeof data[key] === "number" && Number.isFinite(data[key]) ? data[key] : null;
      }
      return ensureFallback()[fallbackKey];
    };

    const readOptionalString = (key, fallbackKey) => {
      if (hasProp(key)) {
        return typeof data[key] === "string" ? data[key] : null;
      }
      return ensureFallback()[fallbackKey];
    };

    const qaPassCount = readNonNegInt("qa_pass_count", "qaPassCount");
    const qaFailCount = readNonNegInt("qa_fail_count", "qaFailCount");
    const uiPassCount = readNonNegInt("ui_pass_count", "uiPassCount");
    const uiFailCount = readNonNegInt("ui_fail_count", "uiFailCount");
    const gatePassCount = hasProp("gate_pass_count")
      ? readNonNegInt("gate_pass_count", "gatePassCount")
      : qaPassCount + uiPassCount;
    const gateFailCount = hasProp("gate_fail_count")
      ? readNonNegInt("gate_fail_count", "gateFailCount")
      : qaFailCount + uiFailCount;

    const qaTotal = qaPassCount + qaFailCount;
    const uiTotal = uiPassCount + uiFailCount;
    const gateTotal = gatePassCount + gateFailCount;

    const qaPassRatePercent = hasProp("qa_pass_rate_percent")
      ? readOptionalNumber("qa_pass_rate_percent", "qaPassRatePercent")
      : qaTotal > 0
        ? Math.round((qaPassCount / qaTotal) * 1000) / 10
        : null;
    const uiPassRatePercent = hasProp("ui_pass_rate_percent")
      ? readOptionalNumber("ui_pass_rate_percent", "uiPassRatePercent")
      : uiTotal > 0
        ? Math.round((uiPassCount / uiTotal) * 1000) / 10
        : null;
    const gatePassRatePercent = hasProp("gate_pass_rate_percent")
      ? readOptionalNumber("gate_pass_rate_percent", "gatePassRatePercent")
      : gateTotal > 0
        ? Math.round((gatePassCount / gateTotal) * 1000) / 10
        : null;

    return {
      runs24h: readNonNegInt("runs_24h", "runs24h"),
      avgCycles: readOptionalNumber("avg_cycles", "avgCycles"),
      qaPassCount,
      qaFailCount,
      qaPassRatePercent,
      uiPassCount,
      uiFailCount,
      uiPassRatePercent,
      gatePassCount,
      gateFailCount,
      gatePassRatePercent,
      fails24h: readNonNegInt("fails_24h", "fails24h"),
      cleanStreak: readNonNegInt("clean_streak", "cleanStreak"),
      lastFailTs: readOptionalString("last_fail_ts", "lastFailTs"),
      lastFailRole: readOptionalString("last_fail_role", "lastFailRole"),
    };
  }

  function renderOverviewTelemetryKpis(telemetry) {
    const referenceNowMs = getReferenceNowMs();
    const metrics = resolveOverviewTelemetryMetrics(telemetry, referenceNowMs);
    const tickets = state.latestTickets;
    const ticketsAvailable = Boolean(tickets && tickets.status !== "unavailable");

    // Card 1: Tickets Shipped
    if (ticketsAvailable) {
      const byStatus =
        tickets.by_status && typeof tickets.by_status === "object" ? tickets.by_status : {};
      const doneCount = Number(byStatus.done) || 0;
      const openCount = Number(byStatus.open) || 0;
      const activeCount = (Number(byStatus.in_progress) || 0) + (Number(byStatus.in_review) || 0);
      const blockedCount = Number(byStatus.blocked) || 0;
      if (els.kpiShippedValue) {
        els.kpiShippedValue.textContent = `${doneCount} Done`;
      }
      setKpiSubSegments(els.kpiShippedSub, [
        `${openCount} open`,
        `${activeCount} active`,
        `${blockedCount} blocked`,
      ]);
    } else {
      if (els.kpiShippedValue) {
        els.kpiShippedValue.textContent = "—";
      }
      if (els.kpiShippedSub) {
        clearNode(els.kpiShippedSub);
        els.kpiShippedSub.textContent = "Tickets unavailable";
      }
    }

    // Card 2: 24h Velocity
    if (els.kpiVelocityValue) {
      if (ticketsAvailable) {
        const ticketList = Array.isArray(tickets.tickets) ? tickets.tickets : [];
        let shipped24h = 0;
        for (const ticket of ticketList) {
          if (String(ticket?.status || "").trim().toLowerCase() !== "done") {
            continue;
          }
          const updatedMs = parseStrictIsoTimestampMs(ticket?.updated_at);
          if (isWithin24hWindow(updatedMs, referenceNowMs)) {
            shipped24h += 1;
          }
        }
        els.kpiVelocityValue.textContent = `${shipped24h} shipped`;
      } else {
        els.kpiVelocityValue.textContent = "—";
      }
    }
    const avgCyclesText =
      typeof metrics.avgCycles === "number" && Number.isFinite(metrics.avgCycles)
        ? metrics.avgCycles.toFixed(1)
        : "—";
    const avgShipSec = computeAverageTicketShipSeconds();
    const velocitySegments = [
      `${metrics.runs24h} agent steps`,
      `${avgCyclesText} avg cycles`,
    ];
    if (avgShipSec !== null) {
      velocitySegments.push(`avg ${formatCompactElapsed(avgShipSec)}`);
    }
    setKpiSubSegments(els.kpiVelocitySub, velocitySegments);

    // Card 3: Gate Pass Rate (QA vs UI)
    const qaTotal = metrics.qaPassCount + metrics.qaFailCount;
    const uiTotal = metrics.uiPassCount + metrics.uiFailCount;
    const gateTotal = metrics.gatePassCount + metrics.gateFailCount;
    if (els.kpiGatesValue) {
      els.kpiGatesValue.textContent =
        gateTotal > 0 &&
        typeof metrics.gatePassRatePercent === "number" &&
        Number.isFinite(metrics.gatePassRatePercent)
          ? formatPercent(metrics.gatePassRatePercent)
          : "—";
    }
    const qaPart =
      qaTotal > 0 &&
      typeof metrics.qaPassRatePercent === "number" &&
      Number.isFinite(metrics.qaPassRatePercent)
        ? `QA ${Math.round(metrics.qaPassRatePercent)}% (${metrics.qaPassCount}/${qaTotal})`
        : "QA — (0/0)";
    const uiPart =
      uiTotal > 0 &&
      typeof metrics.uiPassRatePercent === "number" &&
      Number.isFinite(metrics.uiPassRatePercent)
        ? `UI ${Math.round(metrics.uiPassRatePercent)}% (${metrics.uiPassCount}/${uiTotal})`
        : "UI — (0/0)";
    setKpiSubSegments(els.kpiGatesSub, [qaPart, uiPart]);

    // Card 4: Pipeline Friction
    if (els.kpiCardFriction && els.kpiCardFriction.classList) {
      els.kpiCardFriction.classList.remove(
        "is-friction-clean",
        "is-friction-warn",
        "is-friction-danger"
      );
      if (metrics.fails24h === 0) {
        els.kpiCardFriction.classList.add("is-friction-clean");
      } else if (metrics.cleanStreak === 0 || metrics.fails24h >= 3) {
        els.kpiCardFriction.classList.add("is-friction-danger");
      } else {
        els.kpiCardFriction.classList.add("is-friction-warn");
      }
    }
    if (els.kpiFrictionValue) {
      if (metrics.fails24h === 0) {
        els.kpiFrictionValue.textContent = `Clean · ${metrics.cleanStreak} streak`;
      } else {
        const failWord = metrics.fails24h === 1 ? "fail" : "fails";
        els.kpiFrictionValue.textContent = `${metrics.fails24h} ${failWord} (24h)`;
      }
    }
    if (els.kpiFrictionSub) {
      clearNode(els.kpiFrictionSub);
      const hasFailRecord =
        Boolean(metrics.lastFailTs) ||
        (metrics.lastFailTs === "" && Boolean(metrics.lastFailRole));
      if (hasFailRecord) {
        const relTime = formatRelativePastTime(metrics.lastFailTs, referenceNowMs);
        const roleLabel = formatActorRoleLabel(metrics.lastFailRole);
        els.kpiFrictionSub.textContent = `Last fail: ${relTime} (${roleLabel})`;
      } else {
        els.kpiFrictionSub.textContent = "No failures recorded";
      }
    }
  }

  function renderTelemetry(telemetry) {
    state.latestTelemetry = telemetry;
    const statusInfo = collectorStatusMeta(telemetry.status);
    setBadge(els.telemetryStatusBadge, statusInfo.label, statusInfo.variant);
    const runs = Array.isArray(telemetry.runs) ? telemetry.runs : [];
    const isExpanded = Boolean(state.overviewTelemetryExpanded);
    const visibleRuns = isExpanded ? runs : runs.slice(0, DEFAULT_OVERVIEW_TELEMETRY_LIMIT);

    els.telemetrySummary.textContent =
      runs.length === 0
        ? `0 of ${telemetry.filtered_runs} matching (${telemetry.total_runs} total)`
        : `Showing ${visibleRuns.length} of ${telemetry.filtered_runs} matching (${telemetry.total_runs} total)`;
    setNotice(els.telemetryNotice, telemetry.error, telemetry.status === "unavailable");

    renderOverviewTelemetryKpis(telemetry);

    syncSelectOptions(
      els.filterProject,
      telemetry.available_projects || [],
      "All projects",
      state.filters.project
    );
    syncSelectOptions(
      els.filterRole,
      telemetry.available_roles || [],
      "All roles",
      state.filters.role
    );
    if (els.filterCrew) {
      syncSelectOptions(
        els.filterCrew,
        telemetry.available_crews || [],
        "All crews",
        state.filters.crew
      );
    }
    syncSelectOptions(
      els.filterStatus,
      telemetry.available_statuses || [],
      "All statuses",
      state.filters.status
    );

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

    if (els.telemetryDisclosureBar && runs.length <= DEFAULT_OVERVIEW_TELEMETRY_LIMIT) {
      swapChildren(els.telemetryDisclosureBar);
      els.telemetryDisclosureBar.classList.add("hidden");
    }

    if (runs.length === 0) {
      const row = el("tr");
      const hasFilters = Boolean(
        state.filters.project || state.filters.role || state.filters.crew || state.filters.status
      );
      const cell = el(
        "td",
        "table-empty",
        hasFilters
          ? "No telemetry runs match the selected filters."
          : "No agent telemetry runs recorded yet."
      );
      cell.colSpan = 5;
      row.appendChild(cell);
      swapChildren(els.telemetryTableBody, row);
      return;
    }

    const rowsFrag =
      typeof document.createDocumentFragment === "function"
        ? document.createDocumentFragment()
        : null;
    const rowsList = [];
    const seenSignatures = new Map();
    for (const run of visibleRuns) {
      const row = el("tr");
      row.appendChild(el("td", "cell-ts mono", formatTimestamp(run.ts)));
      row.appendChild(el("td", "cell-project mono", run.project));

      const roleCell = el("td", "cell-role");
      const normalizedRole = String(run.role || "").trim().toLowerCase();
      if (AGENT_ROLES.includes(normalizedRole)) {
        const roleBtn = el("button", "badge badge-info badge-link", run.role);
        roleBtn.type = "button";
        const roleTooltip = `Open ${run.role} tab`;
        setCustomTooltip(roleBtn, roleTooltip, roleTooltip);
        roleBtn.addEventListener("click", () => {
          setActiveTab(normalizedRole, { focusTab: true });
        });
        roleCell.appendChild(roleBtn);
      } else {
        roleCell.appendChild(el("span", "badge badge-info", run.role));
      }
      const crewLabel = typeof run.crew === "string" ? run.crew.trim() : "";
      if (crewLabel) {
        const crewTag = el("span", "run-crew-tag mono", crewLabel);
        crewTag.setAttribute("data-crew-label", "true");
        roleCell.appendChild(crewTag);
      }
      row.appendChild(roleCell);

      const statusCell = el("td");
      statusCell.appendChild(
        el(
          "span",
          `badge badge-${runStatusBadgeVariant(run.status)}`,
          String(run.status).toUpperCase()
        )
      );
      row.appendChild(statusCell);

      const dupIdx = nextDuplicateIndex(seenSignatures, buildRunSignature(run));
      const notesCell = el("td", "cell-notes");
      notesCell.appendChild(
        createClampableNote({
          text: run.notes,
          fallback: "—",
          clampLines: NOTE_CLAMP_2_LINES,
          maxChars: NOTE_CLAMP_2_CHARS,
          key: buildRunNoteKey("overview", run, dupIdx),
          noteIdPrefix: "ov-note",
          activityRow: true,
          project: run.project || "",
        })
      );
      row.appendChild(notesCell);
      if (rowsFrag) {
        rowsFrag.appendChild(row);
      } else {
        rowsList.push(row);
      }
    }
    if (rowsFrag) {
      swapChildren(els.telemetryTableBody, rowsFrag);
    } else {
      swapChildren(els.telemetryTableBody, ...rowsList);
    }

    if (els.telemetryDisclosureBar) {
      if (runs.length > DEFAULT_OVERVIEW_TELEMETRY_LIMIT) {
        const discFrag =
          typeof document.createDocumentFragment === "function"
            ? document.createDocumentFragment()
            : null;
        const discMeta = el(
          "span",
          "panel-meta mono",
          `Showing ${visibleRuns.length} of ${runs.length} matching runs`
        );
        const toggleBtn = el(
          "button",
          "btn-secondary btn-disclosure",
          isExpanded ? "Show fewer" : `Show all ${runs.length} runs`
        );
        toggleBtn.type = "button";
        toggleBtn.setAttribute("aria-expanded", String(isExpanded));
        toggleBtn.addEventListener("click", () => {
          state.overviewTelemetryExpanded = !state.overviewTelemetryExpanded;
          if (state.latestTelemetry) {
            renderTelemetry(state.latestTelemetry);
          }
        });
        if (discFrag) {
          discFrag.appendChild(discMeta);
          discFrag.appendChild(toggleBtn);
          swapChildren(els.telemetryDisclosureBar, discFrag);
        } else {
          swapChildren(els.telemetryDisclosureBar, discMeta, toggleBtn);
        }
        els.telemetryDisclosureBar.classList.remove("hidden");
      } else {
        swapChildren(els.telemetryDisclosureBar);
        els.telemetryDisclosureBar.classList.add("hidden");
      }
    }
  }

  function truncateWorkloadTooltip(text, maxChars) {
    const limit =
      typeof maxChars === "number" && Number.isFinite(maxChars)
        ? maxChars
        : typeof WORKLOAD_TOOLTIP_MAX_CHARS === "number"
          ? WORKLOAD_TOOLTIP_MAX_CHARS
          : 160;
    const cleaned = String(text === null || text === undefined ? "" : text)
      .replace(/\s+/g, " ")
      .trim();
    if (!cleaned) {
      return "";
    }
    if (cleaned.length <= limit) {
      return cleaned;
    }
    return `${cleaned.slice(0, Math.max(1, limit - 1))}…`;
  }

  function buildWorkloadIdentityKey(kind, data) {
    if (kind === "container") {
      const rawId = data && data.id !== undefined && data.id !== null ? String(data.id) : "";
      const names =
        data && Array.isArray(data.names) ? data.names.map((name) => String(name)).join(",") : "";
      const image = data && data.image !== undefined && data.image !== null ? String(data.image) : "";
      const created =
        data && data.created !== undefined && data.created !== null ? String(data.created) : "";
      const ident = rawId || names || "unknown";
      return `ctr:${ident}:${shortHash(`${image}|${created}`)}`;
    }
    const pid = data && data.pid !== undefined && data.pid !== null ? String(data.pid) : "0";
    const category =
      data && data.category !== undefined && data.category !== null ? String(data.category) : "proc";
    const command =
      data && data.command !== undefined && data.command !== null ? String(data.command) : "";
    return `proc:${pid}:${category}:${shortHash(command)}`;
  }

  function cloneWorkloadData(kind, data) {
    if (!data || typeof data !== "object") {
      return {};
    }
    if (kind === "container") {
      return {
        id: data.id !== undefined && data.id !== null ? String(data.id) : "",
        names: Array.isArray(data.names) ? data.names.map((name) => String(name)) : [],
        image: data.image !== undefined && data.image !== null ? String(data.image) : "",
        status: data.status !== undefined && data.status !== null ? String(data.status) : "",
        state: data.state !== undefined && data.state !== null ? String(data.state) : "",
        created: data.created !== undefined && data.created !== null ? String(data.created) : "",
      };
    }
    return {
      pid: Number(data.pid || 0),
      category: data.category !== undefined && data.category !== null ? String(data.category) : "pytest",
      command: data.command !== undefined && data.command !== null ? String(data.command) : "",
      elapsed_seconds: Number(data.elapsed_seconds || 0),
      cpu_percent: Number(data.cpu_percent || 0),
      mem_percent: Number(data.mem_percent || 0),
    };
  }

  function cloneWorkloadEntries(entries) {
    if (!Array.isArray(entries)) {
      return [];
    }
    return entries.map((entry) => ({
      key: entry.key,
      kind: entry.kind,
      data: cloneWorkloadData(entry.kind, entry.data),
      status: entry.status,
      firstSeenAt: entry.firstSeenAt,
      lastSeenAt: entry.lastSeenAt,
      exitedAt: entry.exitedAt,
      seq: entry.seq,
    }));
  }

  function formatWorkloadExitAge(exitedAtMs, nowMs = null) {
    const start = Number(exitedAtMs);
    const now = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now();
    if (!Number.isFinite(start) || !Number.isFinite(now)) {
      return "Exited · 0s ago";
    }
    const seconds = Math.max(0, Math.floor((now - start) / 1000));
    return `Exited · ${seconds}s ago`;
  }

  function ensureWorkloadStateMaps() {
    if (!state.workloadsExpanded) {
      state.workloadsExpanded = Object.create(null);
    }
    if (!state.workloadBuffers) {
      state.workloadBuffers = Object.create(null);
    }
    if (!state.workloadFrozen) {
      state.workloadFrozen = Object.create(null);
    }
    if (!state.workloadFrozenSnapshot) {
      state.workloadFrozenSnapshot = Object.create(null);
    }
    if (!state.workloadScrollTop) {
      state.workloadScrollTop = Object.create(null);
    }
    if (!state.workloadLatestAgentPayloads) {
      state.workloadLatestAgentPayloads = Object.create(null);
    }
  }

  function pruneWorkloadExpandedKeys(scopeKey) {
    ensureWorkloadStateMaps();
    const prefix = `${scopeKey}:`;
    const activeKeys = new Set();
    const bufEntries = Array.isArray(state.workloadBuffers[scopeKey])
      ? state.workloadBuffers[scopeKey]
      : [];
    for (const entry of bufEntries) {
      if (entry && entry.key) {
        activeKeys.add(`${prefix}${entry.key}`);
      }
    }
    const frozenSnap = state.workloadFrozenSnapshot[scopeKey];
    if (frozenSnap && Array.isArray(frozenSnap.entries)) {
      for (const entry of frozenSnap.entries) {
        if (entry && entry.key) {
          activeKeys.add(`${prefix}${entry.key}`);
        }
      }
    }
    for (const key of Object.keys(state.workloadsExpanded)) {
      if (key.startsWith(prefix) && !activeKeys.has(key)) {
        delete state.workloadsExpanded[key];
      }
    }
  }

  function pruneExpiredWorkloadEntries(scope, nowMs = null) {
    ensureWorkloadStateMaps();
    const resolvedNow = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now();
    const retentionMs = typeof WORKLOAD_RETENTION_MS === "number" ? WORKLOAD_RETENTION_MS : 60000;
    const scopeKey = String(scope || "overview");
    const entries = state.workloadBuffers[scopeKey];
    if (!Array.isArray(entries) || entries.length === 0) {
      return false;
    }
    const next = entries.filter((entry) => {
      if (!entry || entry.status !== "exited") {
        return true;
      }
      if (typeof entry.exitedAt !== "number" || !Number.isFinite(entry.exitedAt)) {
        return false;
      }
      return resolvedNow - entry.exitedAt < retentionMs;
    });
    if (next.length !== entries.length) {
      state.workloadBuffers[scopeKey] = next;
      pruneWorkloadExpandedKeys(scopeKey);
      return true;
    }
    return false;
  }

  function syncWorkloadBuffer(scope, incomingItems, nowMs = null) {
    ensureWorkloadStateMaps();
    const resolvedNow = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now();
    const retentionMs = typeof WORKLOAD_RETENTION_MS === "number" ? WORKLOAD_RETENTION_MS : 60000;
    const maxItems = typeof WORKLOAD_RING_BUFFER_MAX === "number" ? WORKLOAD_RING_BUFFER_MAX : 20;
    const scopeKey = String(scope || "overview");
    const prevEntries = Array.isArray(state.workloadBuffers[scopeKey])
      ? state.workloadBuffers[scopeKey]
      : [];
    const prevMap = new Map();
    for (const entry of prevEntries) {
      if (entry && entry.key) {
        prevMap.set(entry.key, entry);
      }
    }

    const liveKeys = new Set();
    const dupCounts = new Map();
    const liveEntries = [];
    const items = Array.isArray(incomingItems) ? incomingItems : [];

    for (const item of items) {
      if (!item || !item.data) {
        continue;
      }
      const kind = item.kind === "container" ? "container" : "process";
      const baseKey = buildWorkloadIdentityKey(kind, item.data);
      const dupIdx = dupCounts.get(baseKey) || 0;
      dupCounts.set(baseKey, dupIdx + 1);
      const key = dupIdx === 0 ? baseKey : `${baseKey}#${dupIdx}`;
      liveKeys.add(key);

      const existing = prevMap.get(key);
      let nextSeq;
      if (existing && existing.status === "live") {
        nextSeq = existing.seq;
      } else {
        state.workloadBufferSeq = (state.workloadBufferSeq || 0) + 1;
        nextSeq = state.workloadBufferSeq;
      }
      liveEntries.push({
        key,
        kind,
        data: cloneWorkloadData(kind, item.data),
        status: "live",
        firstSeenAt: existing ? existing.firstSeenAt : resolvedNow,
        lastSeenAt: resolvedNow,
        exitedAt: null,
        seq: nextSeq,
      });
    }

    const exitedEntries = [];
    for (const prev of prevEntries) {
      if (!prev || !prev.key || liveKeys.has(prev.key)) {
        continue;
      }
      const exitedAt =
        prev.status === "exited" && typeof prev.exitedAt === "number" ? prev.exitedAt : resolvedNow;
      if (resolvedNow - exitedAt >= retentionMs) {
        continue;
      }
      exitedEntries.push({
        key: prev.key,
        kind: prev.kind,
        data: cloneWorkloadData(prev.kind, prev.data),
        status: "exited",
        firstSeenAt: prev.firstSeenAt,
        lastSeenAt: prev.lastSeenAt,
        exitedAt,
        seq: prev.seq,
      });
    }

    exitedEntries.sort((a, b) => {
      if (b.exitedAt !== a.exitedAt) {
        return b.exitedAt - a.exitedAt;
      }
      if (b.lastSeenAt !== a.lastSeenAt) {
        return b.lastSeenAt - a.lastSeenAt;
      }
      return b.seq - a.seq;
    });

    const capped = [...liveEntries, ...exitedEntries].slice(0, maxItems);
    state.workloadBuffers[scopeKey] = capped;
    pruneWorkloadExpandedKeys(scopeKey);
    return capped;
  }

  function hasExitedWorkloadEntries(entries) {
    return Array.isArray(entries) && entries.some((entry) => entry && entry.status === "exited");
  }

  function getDisplayedWorkloadSnapshot(scope, nowMs = null) {
    ensureWorkloadStateMaps();
    const resolvedNow = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now();
    const scopeKey = String(scope || "overview");
    if (state.workloadFrozen[scopeKey]) {
      const snap = state.workloadFrozenSnapshot[scopeKey];
      return {
        isFrozen: true,
        nowMs: snap && typeof snap.frozenAt === "number" ? snap.frozenAt : resolvedNow,
        entries: snap && Array.isArray(snap.entries) ? snap.entries : [],
      };
    }
    pruneExpiredWorkloadEntries(scopeKey, resolvedNow);
    return {
      isFrozen: false,
      nowMs: resolvedNow,
      entries: Array.isArray(state.workloadBuffers[scopeKey])
        ? state.workloadBuffers[scopeKey]
        : [],
    };
  }

  function stopWorkloadAgeTicker() {
    if (state.workloadAgeTimerId !== null) {
      if (typeof window.clearInterval === "function") {
        window.clearInterval(state.workloadAgeTimerId);
      }
      state.workloadAgeTimerId = null;
    }
  }

  function isWorkloadScopeVisible(scopeKey) {
    if (scopeKey === "overview") {
      return state.activeTab === "overview";
    }
    if (state.activeTab !== scopeKey) {
      return false;
    }
    if (typeof getAgentActiveView === "function") {
      return getAgentActiveView(scopeKey) === "history";
    }
    return Boolean(state.agentActiveView && state.agentActiveView[scopeKey] === "history");
  }

  function hasAnyLiveExitedScope() {
    ensureWorkloadStateMaps();
    for (const scopeKey of Object.keys(state.workloadBuffers)) {
      if (state.workloadFrozen[scopeKey] || !isWorkloadScopeVisible(scopeKey)) {
        continue;
      }
      if (hasExitedWorkloadEntries(state.workloadBuffers[scopeKey])) {
        return true;
      }
    }
    return false;
  }

  function updateMountedAgentWorkloadViewport(role, options = null) {
    const container = els.agentContainers[role];
    if (!container || typeof container.querySelector !== "function") {
      return;
    }
    const listEl = container.querySelector(".agent-workloads-list");
    const freezeBtn = container.querySelector(".workload-freeze-btn");
    const clearBtn = container.querySelector(".workload-clear-btn");
    if (!listEl) {
      return;
    }
    const forceRender = Boolean(options && options.force);
    const idleMsg =
      typeof listEl.getAttribute === "function"
        ? listEl.getAttribute("data-idle-message") || "Idle — no active workloads"
        : "Idle — no active workloads";
    const snap = getDisplayedWorkloadSnapshot(role, Date.now());
    const hasMountedChildren = Boolean(
      (listEl.children && listEl.children.length > 0) ||
        (listEl.childNodes && listEl.childNodes.length > 0)
    );
    if (snap.isFrozen && !forceRender && hasMountedChildren) {
      syncWorkloadControlButtons(
        freezeBtn,
        clearBtn,
        listEl,
        true,
        hasExitedWorkloadEntries(snap.entries)
      );
      if (
        state.workloadScrollTop &&
        typeof state.workloadScrollTop[role] === "number" &&
        Number.isFinite(state.workloadScrollTop[role]) &&
        state.workloadScrollTop[role] > 0 &&
        listEl.scrollTop !== state.workloadScrollTop[role]
      ) {
        listEl.scrollTop = state.workloadScrollTop[role];
      }
      return;
    }
    renderWorkloadEntriesIntoViewport(listEl, snap.entries, {
      scope: role,
      isFrozen: snap.isFrozen,
      nowMs: snap.nowMs,
      idleMessage: idleMsg,
    });
    syncWorkloadControlButtons(
      freezeBtn,
      clearBtn,
      listEl,
      snap.isFrozen,
      hasExitedWorkloadEntries(snap.entries)
    );
  }

  function tickWorkloadExitedAges() {
    const nowMs = Date.now();
    for (const scopeKey of Object.keys(state.workloadBuffers)) {
      if (state.workloadFrozen[scopeKey]) {
        continue;
      }
      const removed = pruneExpiredWorkloadEntries(scopeKey, nowMs);
      if (removed) {
        if (scopeKey === "overview") {
          renderOverviewWorkloadsViewport(nowMs);
        } else {
          updateMountedAgentWorkloadViewport(scopeKey);
        }
      }
    }

    if (typeof document.querySelectorAll === "function") {
      const badges = document.querySelectorAll(
        '.workloads-list:not([data-workload-frozen="true"]) [data-workload-exited-at]'
      );
      for (const badge of badges) {
        const rawExitedAt = badge.getAttribute("data-workload-exited-at");
        const exitedAtMs = Number(rawExitedAt);
        if (Number.isFinite(exitedAtMs)) {
          const nextText = formatWorkloadExitAge(exitedAtMs, nowMs);
          if (badge.textContent !== nextText) {
            badge.textContent = nextText;
          }
        }
      }
    }

    if (!hasAnyLiveExitedScope()) {
      stopWorkloadAgeTicker();
    }
  }

  function syncWorkloadAgeTicker() {
    if (!hasAnyLiveExitedScope()) {
      stopWorkloadAgeTicker();
      return;
    }
    if (state.workloadAgeTimerId === null && typeof window.setInterval === "function") {
      state.workloadAgeTimerId = window.setInterval(tickWorkloadExitedAges, 1000);
    }
  }

  function syncWorkloadControlButtons(freezeBtn, clearBtn, listEl, isFrozen, hasExited) {
    if (freezeBtn) {
      freezeBtn.textContent = isFrozen ? "Resume" : "Freeze";
      freezeBtn.setAttribute("aria-pressed", String(isFrozen));
      freezeBtn.classList.toggle("is-frozen", isFrozen);
      if (typeof setCustomTooltip === "function") {
        setCustomTooltip(
          freezeBtn,
          isFrozen ? "Resume live workload updates" : "Freeze workload list to inspect commands"
        );
      }
    }
    if (clearBtn) {
      clearBtn.disabled = !hasExited;
      clearBtn.setAttribute("aria-disabled", String(!hasExited));
      if (typeof setCustomTooltip === "function") {
        setCustomTooltip(
          clearBtn,
          hasExited ? "Clear recently exited workloads" : "No recently exited workloads to clear"
        );
      }
    }
    if (listEl) {
      listEl.classList.toggle("is-frozen", isFrozen);
      listEl.setAttribute("data-workload-frozen", String(isFrozen));
    }
  }

  function toggleWorkloadFreeze(scope, nowMs = null) {
    ensureWorkloadStateMaps();
    const resolvedNow = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now();
    const scopeKey = String(scope || "overview");
    const currentlyFrozen = Boolean(state.workloadFrozen[scopeKey]);
    if (!currentlyFrozen) {
      pruneExpiredWorkloadEntries(scopeKey, resolvedNow);
      state.workloadFrozen[scopeKey] = true;
      state.workloadFrozenSnapshot[scopeKey] = {
        frozenAt: resolvedNow,
        entries: cloneWorkloadEntries(state.workloadBuffers[scopeKey] || []),
      };
    } else {
      state.workloadFrozen[scopeKey] = false;
      delete state.workloadFrozenSnapshot[scopeKey];
      pruneExpiredWorkloadEntries(scopeKey, resolvedNow);
    }

    if (scopeKey === "overview") {
      renderOverviewWorkloadsViewport(resolvedNow);
    } else {
      updateMountedAgentWorkloadViewport(scopeKey, { force: true });
    }
    syncWorkloadAgeTicker();
  }

  function clearRecentWorkloads(scope, nowMs = null) {
    ensureWorkloadStateMaps();
    const resolvedNow = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now();
    const scopeKey = String(scope || "overview");
    if (Array.isArray(state.workloadBuffers[scopeKey])) {
      state.workloadBuffers[scopeKey] = state.workloadBuffers[scopeKey].filter(
        (entry) => entry && entry.status !== "exited"
      );
    }
    const frozenSnap = state.workloadFrozenSnapshot[scopeKey];
    if (frozenSnap && Array.isArray(frozenSnap.entries)) {
      frozenSnap.entries = frozenSnap.entries.filter(
        (entry) => entry && entry.status !== "exited"
      );
    }
    pruneWorkloadExpandedKeys(scopeKey);

    if (scopeKey === "overview") {
      renderOverviewWorkloadsViewport(resolvedNow);
    } else {
      updateMountedAgentWorkloadViewport(scopeKey, { force: true });
    }
    syncWorkloadAgeTicker();
  }

  function createWorkloadCommandBox(text, options = null) {
    ensureWorkloadStateMaps();
    const commandStr = String(text || "");
    const fullCommand =
      options && options.fullCommand && String(options.fullCommand).trim()
        ? String(options.fullCommand).trim()
        : commandStr;
    const scope = options && options.scope ? String(options.scope) : "overview";
    const itemKey = options && options.key ? String(options.key) : "";
    const expandKey = itemKey ? `${scope}:${itemKey}` : "";
    const isExpanded = Boolean(expandKey && state.workloadsExpanded[expandKey]);

    const box = el(
      "button",
      `workload-command workload-command-btn mono${isExpanded ? " is-expanded" : ""}`
    );
    box.type = "button";
    box.setAttribute("aria-expanded", String(isExpanded));
    if (itemKey) {
      box.setAttribute("data-workload-key", itemKey);
    }
    const tipText = isExpanded ? "Click to collapse command" : "Click to expand full command";
    if (typeof setCustomTooltip === "function") {
      setCustomTooltip(box, tipText);
    }

    const textNode = el("span", "workload-command-text", commandStr);
    if (isExpanded && fullCommand !== commandStr) {
      textNode.textContent = fullCommand;
    }
    box.appendChild(textNode);
    const cue = el("span", "workload-command-cue", isExpanded ? "Collapse" : "Expand");
    cue.setAttribute("aria-hidden", "true");
    box.appendChild(cue);

    box.addEventListener("click", () => {
      const currentlyExpanded = box.classList.contains("is-expanded");
      const nextExpanded = !currentlyExpanded;
      if (expandKey) {
        if (nextExpanded) {
          state.workloadsExpanded[expandKey] = true;
        } else {
          delete state.workloadsExpanded[expandKey];
        }
      }
      box.classList.toggle("is-expanded", nextExpanded);
      box.setAttribute("aria-expanded", String(nextExpanded));
      textNode.textContent = nextExpanded ? fullCommand : commandStr;
      cue.textContent = nextExpanded ? "Collapse" : "Expand";
      if (typeof setCustomTooltip === "function") {
        setCustomTooltip(
          box,
          nextExpanded ? "Click to collapse command" : "Click to expand full command"
        );
      }
    });
    return box;
  }

  function createWorkloadStateBadge(isExited, exitedAt, nowMs) {
    if (isExited) {
      const badge = el(
        "span",
        "badge workload-state-badge is-exited",
        formatWorkloadExitAge(exitedAt, nowMs)
      );
      if (typeof exitedAt === "number" && Number.isFinite(exitedAt)) {
        badge.setAttribute("data-workload-exited-at", String(exitedAt));
      }
      return badge;
    }
    const badge = el("span", "badge workload-state-badge is-live");
    const dot = el("span", "workload-live-dot");
    dot.setAttribute("aria-hidden", "true");
    badge.appendChild(dot);
    badge.appendChild(document.createTextNode("Live"));
    return badge;
  }

  function createWorkloadProcessItem(proc, meta = null) {
    const isExited = Boolean(meta && meta.status === "exited");
    const scope = meta && meta.scope ? String(meta.scope) : "overview";
    const key = meta && meta.key ? String(meta.key) : buildWorkloadIdentityKey("process", proc);
    const nowMs = meta && typeof meta.nowMs === "number" ? meta.nowMs : Date.now();
    const exitedAt = meta && typeof meta.exitedAt === "number" ? meta.exitedAt : nowMs;

    const item = el("article", `workload-item ${isExited ? "is-exited" : "is-live"}`);
    item.setAttribute("data-workload-status", isExited ? "exited" : "live");
    item.setAttribute("data-workload-key", key);

    const header = el("div", "workload-item-header");
    const left = el("div", "workload-item-meta");
    const categoryLabel = proc.category === "pytest" ? "pytest" : "chromium";
    left.appendChild(
      el(
        "span",
        `badge ${isExited ? "badge-neutral" : "badge-info"} workload-category-badge`,
        categoryLabel
      )
    );
    left.appendChild(createWorkloadStateBadge(isExited, exitedAt, nowMs));
    const procCountSuffix =
      Number(proc.process_count || 1) > 1 ? ` · ${proc.process_count} procs` : "";
    left.appendChild(el("span", "workload-item-ident mono", `PID ${proc.pid}${procCountSuffix}`));
    header.appendChild(left);

    const cpuVal = Number(proc.cpu_percent || 0);
    const memVal = Number(proc.mem_percent || 0);
    header.appendChild(
      el(
        "span",
        "workload-item-stats mono",
        `Up ${formatDuration(proc.elapsed_seconds)} · CPU ${cpuVal.toFixed(1)}% · Mem ${memVal.toFixed(1)}%`
      )
    );
    item.appendChild(header);
    item.appendChild(
      createWorkloadCommandBox(proc.display_label || proc.command, {
        scope,
        key,
        fullCommand: proc.command,
      })
    );
    return item;
  }

  function createWorkloadContainerItem(container, meta = null) {
    const isExited = Boolean(meta && meta.status === "exited");
    const scope = meta && meta.scope ? String(meta.scope) : "overview";
    const key = meta && meta.key ? String(meta.key) : buildWorkloadIdentityKey("container", container);
    const nowMs = meta && typeof meta.nowMs === "number" ? meta.nowMs : Date.now();
    const exitedAt = meta && typeof meta.exitedAt === "number" ? meta.exitedAt : nowMs;

    const item = el("article", `workload-item ${isExited ? "is-exited" : "is-live"}`);
    item.setAttribute("data-workload-status", isExited ? "exited" : "live");
    item.setAttribute("data-workload-key", key);

    const header = el("div", "workload-item-header");
    const left = el("div", "workload-item-meta");
    left.appendChild(
      el(
        "span",
        `badge ${isExited ? "badge-neutral" : "badge-info"} workload-category-badge`,
        "podman"
      )
    );
    left.appendChild(createWorkloadStateBadge(isExited, exitedAt, nowMs));

    const shortId = String(container.id || "").slice(0, 12);
    const hasNames = Array.isArray(container.names) && container.names.length > 0;
    const displayName = hasNames ? container.names.join(", ") : shortId;
    const identText = hasNames && shortId ? `${displayName} · ${shortId}` : displayName;
    const identNode = el("span", "workload-item-ident mono", identText || "container");
    if (displayName && typeof setCustomTooltip === "function") {
      const tipLimit = typeof WORKLOAD_TOOLTIP_MAX_CHARS === "number" ? WORKLOAD_TOOLTIP_MAX_CHARS : 160;
      setCustomTooltip(identNode, truncateWorkloadTooltip(displayName, tipLimit));
    }
    left.appendChild(identNode);
    header.appendChild(left);

    header.appendChild(
      el(
        "span",
        "workload-item-stats mono",
        container.status || container.state || "Active"
      )
    );
    item.appendChild(header);

    const detail = container.created
      ? `${container.image} · Created: ${container.created}`
      : container.image;
    item.appendChild(createWorkloadCommandBox(detail, { scope, key }));
    return item;
  }

  function renderWorkloadEntriesIntoViewport(listEl, entries, options) {
    ensureWorkloadStateMaps();
    if (!listEl) {
      return;
    }
    const scope = options && options.scope ? String(options.scope) : "overview";
    const nowMs = options && typeof options.nowMs === "number" ? options.nowMs : Date.now();
    const idleMessage =
      options && options.idleMessage ? String(options.idleMessage) : "Idle — no active workloads";

    const currentScrollTop =
      typeof listEl.scrollTop === "number" && Number.isFinite(listEl.scrollTop)
        ? listEl.scrollTop
        : 0;
    const savedScrollTop =
      currentScrollTop > 0
        ? currentScrollTop
        : typeof state.workloadScrollTop[scope] === "number" &&
            Number.isFinite(state.workloadScrollTop[scope])
          ? state.workloadScrollTop[scope]
          : 0;

    if (!Array.isArray(entries) || entries.length === 0) {
      replaceNodeChildren(listEl, el("div", "workload-idle-strip", idleMessage));
      listEl.scrollTop = 0;
      state.workloadScrollTop[scope] = 0;
      return;
    }

    if (typeof document.createDocumentFragment === "function") {
      const frag = document.createDocumentFragment();
      for (const entry of entries) {
        const meta = {
          scope,
          key: entry.key,
          status: entry.status,
          exitedAt: entry.exitedAt,
          nowMs,
        };
        if (entry.kind === "container") {
          frag.appendChild(createWorkloadContainerItem(entry.data, meta));
        } else {
          frag.appendChild(createWorkloadProcessItem(entry.data, meta));
        }
      }
      replaceNodeChildren(listEl, frag);
    } else {
      const nodes = [];
      for (const entry of entries) {
        const meta = {
          scope,
          key: entry.key,
          status: entry.status,
          exitedAt: entry.exitedAt,
          nowMs,
        };
        if (entry.kind === "container") {
          nodes.push(createWorkloadContainerItem(entry.data, meta));
        } else {
          nodes.push(createWorkloadProcessItem(entry.data, meta));
        }
      }
      replaceNodeChildren(listEl, ...nodes);
    }

    listEl.scrollTop = savedScrollTop;
    state.workloadScrollTop[scope] = savedScrollTop;
  }

  function formatRssMib(rssMib) {
    const val = Number(rssMib || 0);
    if (!Number.isFinite(val) || val <= 0) {
      return "0 MiB";
    }
    if (val >= 1024) {
      return `${(val / 1024).toFixed(2)} GiB`;
    }
    return `${Math.round(val)} MiB`;
  }

  function createAgentResourceRow(res, hostTotalMib) {
    const isService = res.role === "services";
    const isStandalone = typeof res.role === "string" && res.role.startsWith("standalone:");
    const row = el(
      "div",
      `workload-resource-row${isService ? " is-services" : ""}${isStandalone ? " is-standalone" : ""}`
    );
    row.setAttribute("data-resource-group", res.group_key || "");

    const main = el("div", "workload-resource-main");
    const ident = el("div", "workload-resource-ident");

    if (isStandalone) {
      ident.appendChild(el("span", "badge badge-info is-live-running", "Standalone"));
    } else if (res.crew_id) {
      ident.appendChild(el("span", "badge badge-info is-live-running", res.crew_id));
    } else if (isService) {
      ident.appendChild(el("span", "badge badge-neutral", "Hub"));
    }

    if (res.ticket_key) {
      const ticketBtn = el("button", "workload-resource-ticket", res.ticket_key);
      ticketBtn.type = "button";
      setCustomTooltip(ticketBtn, `Inspect ${res.ticket_key} in Boss tab`);
      ticketBtn.addEventListener("click", () => {
        setActiveTab("boss");
        if (typeof navigateToTicketKey === "function") {
          void navigateToTicketKey(res.ticket_key);
        }
      });
      ident.appendChild(ticketBtn);
    } else if (isStandalone && res.project) {
      const projBtn = el("button", "workload-resource-ticket", res.project);
      projBtn.type = "button";
      setCustomTooltip(projBtn, `Open ${res.project} project details`);
      projBtn.addEventListener("click", () => {
        if (typeof openProjectOverviewModal === "function") {
          openProjectOverviewModal(res.project, projBtn);
        }
      });
      ident.appendChild(projBtn);
    }

    const labelText = res.ticket_key
      ? [res.project, res.stage].filter(Boolean).join(" · ") || res.label
      : isStandalone
        ? res.stage || res.label
        : res.label;
    ident.appendChild(el("span", "workload-resource-label", labelText || "Agent"));

    const childTags = Array.isArray(res.child_tags) ? res.child_tags : [];
    for (const tag of childTags) {
      ident.appendChild(el("span", "workload-resource-tag mono", tag));
    }
    main.appendChild(ident);

    const stats = el("div", "workload-resource-stats mono");
    const cpuVal = Number(res.cpu_percent || 0);
    const rssVal = Number(res.rss_mib || 0);
    const ramPct =
      hostTotalMib && hostTotalMib > 0
        ? Math.min(100, Math.max(2, (rssVal / hostTotalMib) * 100))
        : Math.min(100, Math.max(2, Number(res.mem_percent || 0)));

    stats.appendChild(el("span", "", `CPU ${cpuVal.toFixed(1)}%`));
    const ramBar = el("span", "workload-resource-ram-bar");
    ramBar.setAttribute("aria-hidden", "true");
    const ramFill = el("span", "workload-resource-ram-fill");
    if (ramFill.style) {
      ramFill.style.width = `${ramPct.toFixed(1)}%`;
    }
    ramBar.appendChild(ramFill);
    stats.appendChild(ramBar);
    stats.appendChild(el("span", "", formatRssMib(rssVal)));
    stats.appendChild(
      el("span", "", `${Number(res.process_count || 0)} proc${res.process_count === 1 ? "" : "s"}`)
    );
    main.appendChild(stats);
    row.appendChild(main);

    if (res.reasoning_ticker) {
      const ticker = el("div", "workload-reasoning-ticker");
      if (res.current_action) {
        ticker.appendChild(el("span", "workload-reasoning-action mono", res.current_action));
      }
      const tickerText = el("span", "workload-reasoning-text", res.reasoning_ticker);
      setCustomTooltip(tickerText, res.reasoning_ticker);
      ticker.appendChild(tickerText);
      row.appendChild(ticker);
    }

    return row;
  }

  function syncWorkloadsViewButtons(cmdCount) {
    const mode = state.workloadsViewMode === "commands" ? "commands" : "resources";
    if (els.workloadsViewResources) {
      els.workloadsViewResources.classList.toggle("is-active", mode === "resources");
      els.workloadsViewResources.setAttribute("aria-pressed", String(mode === "resources"));
    }
    if (els.workloadsViewCommands) {
      els.workloadsViewCommands.classList.toggle("is-active", mode === "commands");
      els.workloadsViewCommands.setAttribute("aria-pressed", String(mode === "commands"));
      els.workloadsViewCommands.textContent =
        cmdCount > 0 ? `Commands (${cmdCount})` : "Commands";
    }
  }

  function setWorkloadsViewMode(mode) {
    state.workloadsViewMode = mode === "commands" ? "commands" : "resources";
    renderOverviewWorkloadsViewport();
  }

  function renderOverviewWorkloadsViewport(nowMs = null) {
    const resolvedNow = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now();
    const snap = getDisplayedWorkloadSnapshot("overview", resolvedNow);
    const workloads = state.latestWorkloads;
    const agentResources =
      workloads && Array.isArray(workloads.agent_resources) ? workloads.agent_resources : [];
    const hostTotalMib =
      workloads && typeof workloads.host_memory_total_mib === "number"
        ? workloads.host_memory_total_mib
        : null;
    const liveRuns = typeof getLiveCrewRuns === "function" ? getLiveCrewRuns() : [];

    syncWorkloadsViewButtons(snap.entries.length);

    const useResourcesView =
      state.workloadsViewMode !== "commands" &&
      (agentResources.length > 0 || (liveRuns.length > 0 && snap.entries.length === 0));

    if (els.workloadsList && els.workloadsList.classList) {
      els.workloadsList.classList.toggle("is-resources-mode", useResourcesView);
    }

    if (useResourcesView) {
      if (els.workloadsPanel) {
        els.workloadsPanel.classList.toggle("is-idle", false);
      }
      if (agentResources.length > 0) {
        const nodes = agentResources.map((res) => createAgentResourceRow(res, hostTotalMib));
        replaceNodeChildren(els.workloadsList, ...nodes);
      } else {
        const fallbackNodes = liveRuns.map((run, idx) =>
          createAgentResourceRow(
            {
              group_key: `crew:${run.ticket_key || idx}`,
              label: `${run.crew_id || `Crew ${idx + 1}`} · ${run.ticket_key || "—"}`,
              crew_id: run.crew_id || `Crew ${idx + 1}`,
              ticket_key: run.ticket_key,
              project: run.project,
              stage: run.current_stage,
              cpu_percent: 0,
              rss_mib: 0,
              mem_percent: 0,
              process_count: 1,
              child_tags: [],
            },
            hostTotalMib
          )
        );
        replaceNodeChildren(els.workloadsList, ...fallbackNodes);
      }
      syncWorkloadControlButtons(
        els.workloadsFreezeBtn,
        els.workloadsClearBtn,
        els.workloadsList,
        snap.isFrozen,
        hasExitedWorkloadEntries(snap.entries)
      );
      return;
    }

    const isIdle = snap.entries.length === 0 && liveRuns.length === 0;
    if (els.workloadsPanel) {
      els.workloadsPanel.classList.toggle("is-idle", isIdle);
    }
    const idleMsg =
      liveRuns.length > 0
        ? `${liveRuns.length} crew${liveRuns.length === 1 ? "" : "s"} active — no pytest/chromium/podman child commands right now`
        : "Idle — no active workloads";
    renderWorkloadEntriesIntoViewport(els.workloadsList, snap.entries, {
      scope: "overview",
      isFrozen: snap.isFrozen,
      nowMs: snap.nowMs,
      idleMessage: idleMsg,
    });
    syncWorkloadControlButtons(
      els.workloadsFreezeBtn,
      els.workloadsClearBtn,
      els.workloadsList,
      snap.isFrozen,
      hasExitedWorkloadEntries(snap.entries)
    );
  }

  function renderWorkloads(workloads, nowOverride = null) {
    const nowMs =
      typeof nowOverride === "number" && Number.isFinite(nowOverride) ? nowOverride : Date.now();
    state.latestWorkloads = workloads;
    const statusInfo = collectorStatusMeta(workloads.status);
    setBadge(els.workloadsStatusBadge, statusInfo.label, statusInfo.variant);
    els.workloadsUser.textContent = `user: ${workloads.user}`;
    setNotice(els.workloadsNotice, workloads.error, workloads.status === "unavailable");

    els.countPytest.textContent = String(workloads.pytest_count);
    els.countChromium.textContent = String(workloads.chromium_count);
    els.countPodman.textContent = String(workloads.podman_count);

    const processes = Array.isArray(workloads.processes) ? workloads.processes : [];
    const containers = Array.isArray(workloads.containers) ? workloads.containers : [];
    const activeItems = [
      ...processes.map((proc) => ({ kind: "process", data: proc })),
      ...containers.map((container) => ({ kind: "container", data: container })),
    ];

    syncWorkloadBuffer("overview", activeItems, nowMs);

    if (state.workloadFrozen.overview) {
      const snap = getDisplayedWorkloadSnapshot("overview", nowMs);
      syncWorkloadControlButtons(
        els.workloadsFreezeBtn,
        els.workloadsClearBtn,
        els.workloadsList,
        true,
        hasExitedWorkloadEntries(snap.entries)
      );
      syncWorkloadAgeTicker();
      return;
    }

    renderOverviewWorkloadsViewport(nowMs);
    syncWorkloadAgeTicker();
  }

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
        setCustomTooltip(openBtn, `Open ${svc.name} on ${host}:${svc.port}`);
        const targetUrl = `${proto}//${host}:${svc.port}/`;
        openBtn.addEventListener("click", () => {
          if (typeof window !== "undefined" && typeof window.open === "function") {
            window.open(targetUrl, "_blank", "noopener,noreferrer");
          }
        });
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
      const resp = await fetch("/api/services", { cache: "no-store" });
      if (!resp.ok) {
        return;
      }
      const data = await resp.json();
      renderLocalServices(data);
    } catch (_err) {
      // ignore transient poll failure
    }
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
    } else if (snapshot.containers.length === 0) {
      const strip = el("div", "containers-strip containers-strip-idle");
      strip.appendChild(el("span", "containers-strip-text", "No rootless Podman containers running"));
      swapChildren(bodyNode, strip);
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
      for (const container of snapshot.containers) {
        rows.appendChild(createContainerRow(container));
      }
      viewport.appendChild(rows);
      swapChildren(bodyNode, viewport);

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

  function agentStatusBadgeMeta(agent) {
    if (!agent || typeof agent !== "object") {
      return { label: "Idle", variant: "neutral", isLive: false, title: "" };
    }
    if (agent.is_running) {
      const activeCrews = Array.isArray(agent.active_crews)
        ? agent.active_crews.filter(
            (item) =>
              item &&
              typeof item === "object" &&
              typeof item.ticket_key === "string" &&
              item.ticket_key.trim().length > 0
          )
        : [];
      if (activeCrews.length >= 2) {
        const title = activeCrews
          .map((crew) => {
            const rawStage = crew.stage && String(crew.stage).trim();
            const stageLabel =
              rawStage && rawStage.toUpperCase() === "RESEARCH" ? "Research" : rawStage;
            return [
              crew.crew_id && String(crew.crew_id).trim(),
              String(crew.ticket_key).trim(),
              stageLabel,
            ]
              .filter(Boolean)
              .join(" · ");
          })
          .filter(Boolean)
          .join("\n");
        return {
          label: `${activeCrews.length} Running`,
          variant: "info",
          isLive: true,
          title,
        };
      }

      const soleCrew = activeCrews.length === 1 ? activeCrews[0] : null;
      const activeStage = (soleCrew && soleCrew.stage) || agent.active_stage;
      const normalizedActiveStage =
        typeof activeStage === "string" ? activeStage.trim().toUpperCase() : "";
      const activeTicketKey = (soleCrew && soleCrew.ticket_key) || agent.active_ticket_key;
      const activeCrewId =
        soleCrew && soleCrew.crew_id ? String(soleCrew.crew_id).trim() : "";

      let label = activeCrewId || "Running";
      if (soleCrew && soleCrew.cycle !== null && soleCrew.cycle !== undefined) {
        label = activeCrewId ? `${activeCrewId} · C${soleCrew.cycle}` : `Running · C${soleCrew.cycle}`;
      } else if (agent.active_cycle !== null && agent.active_cycle !== undefined) {
        label = activeCrewId ? `${activeCrewId} · C${agent.active_cycle}` : `Running · C${agent.active_cycle}`;
      } else if (normalizedActiveStage === "RESEARCH") {
        label = activeCrewId ? `${activeCrewId} · Research` : "Running · Research";
      } else if (normalizedActiveStage === "BOSS-PLAN") {
        label = activeCrewId ? `${activeCrewId} · Plan` : "Running · Plan";
      } else if (normalizedActiveStage === "BOSS-SHIP") {
        label = activeCrewId ? `${activeCrewId} · Ship` : "Running · Ship";
      } else if (normalizedActiveStage === "UI-DESIGNER") {
        label = activeCrewId ? `${activeCrewId} · Design` : "Running · Design";
      }
      const displayStage = normalizedActiveStage === "RESEARCH" ? "Research" : activeStage;
      const title = [activeCrewId, activeTicketKey, displayStage].filter(Boolean).join(" · ");
      return { label, variant: "info", isLive: true, title };
    }
    const runs = Array.isArray(agent.runs) ? agent.runs.filter(Boolean) : [];
    const fallbackRun =
      runs[0] || (agent.latest_run && typeof agent.latest_run === "object" ? agent.latest_run : null);
    const resolvedStatus = agent.latest_status || (fallbackRun ? fallbackRun.status : null);
    if (resolvedStatus) {
      return {
        label: String(resolvedStatus).toUpperCase(),
        variant: runStatusBadgeVariant(resolvedStatus),
        isLive: false,
        title: "",
      };
    }
    return { label: "Idle", variant: "neutral", isLive: false, title: "" };
  }

  const MAX_MD_BLOCK_DEPTH = 10;
  const MAX_MD_INLINE_DEPTH = 4;
  const MD_CLOSING_PUNCT_RE = /^[.,;:!?)}\]]/;
  const MD_FENCE_OPEN_RE = /^\s{0,3}(\x60{3,})([^\x60]*)$/;
  const MD_FENCE_CLOSE_RE = /^\s{0,3}(\x60{3,})\s*$/;
  const MD_HEADING_RE = /^\s{0,3}(#{1,6})(?:\s+(.*)|\s*)$/;
  const MD_HR_RE = /^\s{0,3}(?:(\*\s*){3,}|(-\s*){3,}|(_\s*){3,})$/;
  const MD_BLOCKQUOTE_RE = /^\s{0,3}> ?(.*)$/;
  const MD_UL_ITEM_RE = /^([ \t]*)([-*+])\s+(.*)$/;
  const MD_OL_ITEM_RE = /^([ \t]*)(\d+)\.\s+(.*)$/;
  const MD_TASK_ITEM_RE = /^\[([ xX])\](?:\s+(.*)|)$/;
  const MD_TABLE_SEP_CELL_RE = /^:?-{1,}:?$/;

  function normalizeMarkdownInput(markdownText) {
    if (markdownText === null || markdownText === undefined) {
      return "";
    }
    return String(markdownText).replace(/\r\n?/g, "\n");
  }

  const AGENT_REPORT_LABELS = Object.freeze({
    boss: "Spec",
    "ui-designer": "Design",
    dev: "Dev Handoff",
    qa: "QA Report",
    "ui-grader": "UI Grade",
  });

  function getAgentActiveView(role) {
    return state.agentActiveView && state.agentActiveView[role] === "history"
      ? "history"
      : "report";
  }

  function getAgentReportLabel(agent) {
    const role = agent && typeof agent.role === "string" ? agent.role : "";
    if (Object.prototype.hasOwnProperty.call(AGENT_REPORT_LABELS, role)) {
      return AGENT_REPORT_LABELS[role];
    }
    return (agent && agent.artifact_filename) || "Report";
  }

  function formatAgentLiveContext(agent, activeCount) {
    const activeCrews =
      agent && Array.isArray(agent.active_crews)
        ? agent.active_crews.filter(
            (item) =>
              item &&
              typeof item === "object" &&
              typeof item.ticket_key === "string" &&
              item.ticket_key.trim().length > 0
          )
        : [];
    if (activeCrews.length >= 2) {
      const crewItems = activeCrews
        .map((crew) => {
          let stageToken = "";
          const stageUpper =
            typeof crew.stage === "string" ? crew.stage.trim().toUpperCase() : "";
          if (crew.cycle !== null && crew.cycle !== undefined) {
            stageToken = `C${crew.cycle}`;
          } else if (stageUpper === "RESEARCH") {
            stageToken = "Research";
          } else if (stageUpper === "BOSS-PLAN") {
            stageToken = "Plan";
          } else if (stageUpper === "BOSS-SHIP") {
            stageToken = "Ship";
          } else if (stageUpper === "UI-DESIGNER") {
            stageToken = "Design";
          } else if (crew.stage) {
            stageToken = String(crew.stage).trim();
          }
          return [
            crew.crew_id && String(crew.crew_id).trim(),
            String(crew.ticket_key).trim(),
            stageToken,
          ]
            .filter(Boolean)
            .join(" · ");
        })
        .filter(Boolean);
      if (activeCount > 0) {
        crewItems.push(`${activeCount} active workload${activeCount === 1 ? "" : "s"}`);
      }
      return crewItems.join(" | ");
    }

    const parts = [];
    if (activeCrews.length === 1) {
      const sole = activeCrews[0];
      if (sole.crew_id && String(sole.crew_id).trim()) {
        parts.push(String(sole.crew_id).trim());
      }
      parts.push(String(sole.ticket_key).trim());
      const soleStage = sole.stage || agent.active_stage;
      if (soleStage) {
        parts.push(
          String(soleStage).trim().toUpperCase() === "RESEARCH"
            ? "Research"
            : String(soleStage)
        );
      }
    } else {
      if (agent && agent.active_ticket_key) {
        parts.push(String(agent.active_ticket_key));
      }
      if (agent && agent.active_stage) {
        parts.push(
          String(agent.active_stage).trim().toUpperCase() === "RESEARCH"
            ? "Research"
            : String(agent.active_stage)
        );
      }
    }
    if (activeCount > 0) {
      parts.push(`${activeCount} active workload${activeCount === 1 ? "" : "s"}`);
    }
    return parts.join(" · ");
  }

  function getArtifactPreviewMode(role) {
    return state.artifactPreviewMode[role] === "raw" ? "raw" : "rendered";
  }

  function measureMarkdownIndent(indentStr) {
    let width = 0;
    for (let i = 0; i < indentStr.length; i += 1) {
      width += indentStr[i] === "\t" ? 2 : 1;
    }
    return width;
  }

  function parseMarkdownListItem(line) {
    const ulMatch = MD_UL_ITEM_RE.exec(line);
    if (ulMatch) {
      return {
        type: "ul",
        indent: measureMarkdownIndent(ulMatch[1]),
        start: 1,
        content: ulMatch[3],
      };
    }
    const olMatch = MD_OL_ITEM_RE.exec(line);
    if (olMatch) {
      const parsedStart = Number.parseInt(olMatch[2], 10);
      return {
        type: "ol",
        indent: measureMarkdownIndent(olMatch[1]),
        start: Number.isFinite(parsedStart) ? parsedStart : 1,
        content: olMatch[3],
      };
    }
    return null;
  }

  function splitMarkdownTableRow(line) {
    let trimmed = line.trim();
    if (trimmed.startsWith("|")) {
      trimmed = trimmed.slice(1);
    }
    if (trimmed.endsWith("|")) {
      let slashCount = 0;
      for (let k = trimmed.length - 2; k >= 0 && trimmed[k] === "\\"; k -= 1) {
        slashCount += 1;
      }
      if (slashCount % 2 === 0) {
        trimmed = trimmed.slice(0, -1);
      }
    }

    const cells = [];
    let current = "";
    let i = 0;
    while (i < trimmed.length) {
      const ch = trimmed[i];
      if (ch === "\\" && i + 1 < trimmed.length && trimmed[i + 1] === "|") {
        current += "|";
        i += 2;
      } else if (ch === "\\" && i + 1 < trimmed.length && trimmed[i + 1] === "\\") {
        let end = i;
        while (end < trimmed.length && trimmed[end] === "\\") {
          end += 1;
        }
        const runLen = end - i;
        if (end < trimmed.length && trimmed[end] === "|") {
          current += "\\".repeat(Math.floor(runLen / 2));
          if (runLen % 2 === 1) {
            current += "|";
            i = end + 1;
          } else {
            i = end;
          }
        } else {
          current += trimmed.slice(i, end);
          i = end;
        }
      } else if (ch === "|") {
        cells.push(current.trim());
        current = "";
        i += 1;
      } else {
        current += ch;
        i += 1;
      }
    }
    cells.push(current.trim());
    return cells;
  }

  function parseMarkdownTableAlignments(separatorLine) {
    if (!separatorLine || !separatorLine.includes("|")) {
      return null;
    }
    const rawCells = splitMarkdownTableRow(separatorLine);
    if (rawCells.length === 0) {
      return null;
    }
    const alignments = [];
    for (const cell of rawCells) {
      if (!MD_TABLE_SEP_CELL_RE.test(cell)) {
        return null;
      }
      const leftColon = cell.startsWith(":");
      const rightColon = cell.endsWith(":");
      if (leftColon && rightColon) {
        alignments.push("center");
      } else if (rightColon) {
        alignments.push("right");
      } else if (leftColon) {
        alignments.push("left");
      } else {
        alignments.push(null);
      }
    }
    return alignments;
  }

  function isMarkdownTableStart(lines, idx) {
    if (idx + 1 >= lines.length) {
      return false;
    }
    const headerLine = lines[idx];
    if (!headerLine || !headerLine.includes("|")) {
      return false;
    }
    return parseMarkdownTableAlignments(lines[idx + 1]) !== null;
  }

  function isMarkdownBlockBoundary(lines, idx) {
    const line = lines[idx];
    if (!line || !line.trim()) {
      return true;
    }
    if (
      MD_FENCE_OPEN_RE.test(line) ||
      MD_HEADING_RE.test(line) ||
      MD_HR_RE.test(line) ||
      MD_BLOCKQUOTE_RE.test(line) ||
      parseMarkdownListItem(line) !== null ||
      isMarkdownTableStart(lines, idx)
    ) {
      return true;
    }
    return false;
  }

  function indexBacktickRuns(text) {
    const runsByLen = new Map();
    let i = 0;
    while (i < text.length) {
      if (text[i] === "`") {
        let end = i + 1;
        while (end < text.length && text[end] === "`") {
          end += 1;
        }
        const len = end - i;
        let list = runsByLen.get(len);
        if (!list) {
          list = [];
          runsByLen.set(len, list);
        }
        list.push(i);
        i = end;
      } else {
        i += 1;
      }
    }
    return runsByLen;
  }

  function findNextBacktickRun(runsByLen, tickLen, minPos) {
    const positions = runsByLen.get(tickLen);
    if (!positions || positions.length === 0) {
      return -1;
    }
    let lo = 0;
    let hi = positions.length - 1;
    let ans = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (positions[mid] >= minPos) {
        ans = positions[mid];
        hi = mid - 1;
      } else {
        lo = mid + 1;
      }
    }
    return ans;
  }

  function findClosingBold(text, searchStart, runsByLen) {
    let pos = searchStart;
    let unmatchedSingleStar = false;

    while (pos < text.length) {
      if (text[pos] === "`") {
        let end = pos + 1;
        while (end < text.length && text[end] === "`") {
          end += 1;
        }
        const tickLen = end - pos;
        const closeTick = findNextBacktickRun(runsByLen, tickLen, end);
        if (closeTick !== -1) {
          pos = closeTick + tickLen;
          continue;
        }
        pos = end;
        continue;
      }

      if (text[pos] === "*") {
        let runEnd = pos + 1;
        while (runEnd < text.length && text[runEnd] === "*") {
          runEnd += 1;
        }
        const runLen = runEnd - pos;
        if (runLen === 1) {
          const nextChar = pos + 1 < text.length ? text[pos + 1] : "";
          const prevChar = pos > searchStart ? text[pos - 1] : "";
          if (!unmatchedSingleStar && nextChar && !/\s/.test(nextChar) && !MD_CLOSING_PUNCT_RE.test(nextChar)) {
            unmatchedSingleStar = true;
          } else if (unmatchedSingleStar && prevChar && !/\s/.test(prevChar)) {
            unmatchedSingleStar = false;
          }
          pos = runEnd;
          continue;
        }
        if (runLen >= 2 && runLen <= 3 && pos > searchStart && !/\s/.test(text[pos - 1])) {
          if (runLen === 3 && unmatchedSingleStar) {
            return pos + 1;
          }
          return pos;
        }
        pos = runEnd;
        continue;
      }

      pos += 1;
    }

    return -1;
  }

  function findClosingItalic(text, searchStart, runsByLen) {
    let pos = searchStart;
    while (pos < text.length) {
      if (text[pos] === "`") {
        let end = pos + 1;
        while (end < text.length && text[end] === "`") {
          end += 1;
        }
        const tickLen = end - pos;
        const closeTick = findNextBacktickRun(runsByLen, tickLen, end);
        if (closeTick !== -1) {
          pos = closeTick + tickLen;
          continue;
        }
        pos = end;
        continue;
      }

      if (text[pos] === "*") {
        let runEnd = pos + 1;
        while (runEnd < text.length && text[runEnd] === "*") {
          runEnd += 1;
        }
        const runLen = runEnd - pos;
        if (runLen === 1) {
          if (pos > searchStart && !/\s/.test(text[pos - 1])) {
            return pos;
          }
          pos = runEnd;
          continue;
        }
        if (runLen === 2) {
          const nextChar = runEnd < text.length ? text[runEnd] : "";
          if (nextChar && !/\s/.test(nextChar) && nextChar !== "*") {
            const boldClose = findClosingBold(text, runEnd, runsByLen);
            if (boldClose !== -1) {
              pos = boldClose + 2;
              continue;
            }
          }
        }
        pos = runEnd;
        continue;
      }

      pos += 1;
    }

    return -1;
  }

  function classifyMarkdownLinkUrl(rawUrl) {
    if (typeof rawUrl !== "string") {
      return null;
    }
    if (/[\u0000-\u001F\u007F]/.test(rawUrl)) {
      return null;
    }
    let candidate = rawUrl.trim();
    if (!candidate) {
      return null;
    }
    if (candidate.startsWith("<") && candidate.endsWith(">")) {
      candidate = candidate.slice(1, -1).trim();
      if (!candidate) {
        return null;
      }
    }

    if (/^https?:\/\//i.test(candidate)) {
      if (/\s/.test(candidate)) {
        return null;
      }
      try {
        const parsed = new URL(candidate);
        if (
          (parsed.protocol === "http:" || parsed.protocol === "https:") &&
          Boolean(parsed.hostname)
        ) {
          return { kind: "external", href: parsed.href };
        }
      } catch {
        return null;
      }
      return null;
    }

    if (/^file:\/\//i.test(candidate)) {
      const rawPath = candidate.slice(7);
      if (!rawPath || !rawPath.trim() || /^\/+$/.test(rawPath.trim())) {
        return null;
      }
      let fullPath = rawPath;
      if (fullPath.includes("%")) {
        try {
          const decoded = decodeURIComponent(fullPath);
          if (!/[\u0000-\u001F\u007F]/.test(decoded)) {
            fullPath = decoded;
          }
        } catch {
          fullPath = rawPath;
        }
      }
      return { kind: "file", fullPath };
    }

    return null;
  }

  function formatFileLinkLabel(label) {
    const trimmed = label.trim();
    if (trimmed.length >= 3 && trimmed.startsWith("`") && trimmed.endsWith("`")) {
      const inner = trimmed.slice(1, -1);
      if (!inner.includes("`")) {
        const normalized =
          inner.length >= 2 &&
          inner.startsWith(" ") &&
          inner.endsWith(" ") &&
          inner.trim().length > 0
            ? inner.slice(1, -1)
            : inner;
        if (normalized.trim().length > 0) {
          return normalized;
        }
      }
    }
    return label;
  }

  function indexMarkdownLinkDelimiters(text, runsByLen) {
    const bracketMatches = new Map();
    const parenMatches = new Map();
    const bracketStack = [];
    const parenStack = [];

    let pos = 0;
    while (pos < text.length) {
      const ch = text[pos];
      if (ch === "\n") {
        bracketStack.length = 0;
        parenStack.length = 0;
        pos += 1;
        continue;
      }
      if (ch === "`") {
        let end = pos + 1;
        while (end < text.length && text[end] === "`") {
          end += 1;
        }
        const tickLen = end - pos;
        const closeTick = findNextBacktickRun(runsByLen, tickLen, end);
        if (closeTick !== -1) {
          pos = closeTick + tickLen;
          continue;
        }
        pos = end;
        continue;
      }
      if (ch === "[") {
        bracketStack.push(pos);
      } else if (ch === "]") {
        if (bracketStack.length > 0) {
          bracketMatches.set(bracketStack.pop(), pos);
        }
      } else if (ch === "(") {
        parenStack.push(pos);
      } else if (ch === ")") {
        if (parenStack.length > 0) {
          parenMatches.set(parenStack.pop(), pos);
        }
      }
      pos += 1;
    }

    return { bracketMatches, parenMatches };
  }

  function parseMarkdownLinkAt(text, startIndex, runsByLen, linkIndex = null) {
    if (
      typeof text !== "string" ||
      startIndex < 0 ||
      startIndex >= text.length ||
      text[startIndex] !== "["
    ) {
      return null;
    }
    if (startIndex > 0 && text[startIndex - 1] === "!") {
      return null;
    }

    let closeBracket = -1;
    if (linkIndex) {
      const matched = linkIndex.bracketMatches.get(startIndex);
      if (matched === undefined) {
        return null;
      }
      closeBracket = matched;
    } else {
      let bracketDepth = 1;
      let pos = startIndex + 1;
      while (pos < text.length) {
        const ch = text[pos];
        if (ch === "\n") {
          return null;
        }
        if (ch === "`") {
          let end = pos + 1;
          while (end < text.length && text[end] === "`") {
            end += 1;
          }
          const tickLen = end - pos;
          const closeTick = findNextBacktickRun(runsByLen, tickLen, end);
          if (closeTick !== -1) {
            pos = closeTick + tickLen;
            continue;
          }
          pos = end;
          continue;
        }
        if (ch === "[") {
          bracketDepth += 1;
        } else if (ch === "]") {
          bracketDepth -= 1;
          if (bracketDepth === 0) {
            closeBracket = pos;
            break;
          }
        }
        pos += 1;
      }
      if (closeBracket === -1) {
        return null;
      }
    }

    const label = text.slice(startIndex + 1, closeBracket);
    if (!label.trim()) {
      return null;
    }

    const urlOpen = closeBracket + 1;
    if (urlOpen >= text.length || text[urlOpen] !== "(") {
      return null;
    }

    let closeParen = -1;
    if (linkIndex) {
      const matched = linkIndex.parenMatches.get(urlOpen);
      if (matched === undefined) {
        return null;
      }
      closeParen = matched;
    } else {
      let parenDepth = 1;
      let pos = urlOpen + 1;
      while (pos < text.length) {
        const ch = text[pos];
        if (ch === "\n") {
          return null;
        }
        if (ch === "(") {
          parenDepth += 1;
        } else if (ch === ")") {
          parenDepth -= 1;
          if (parenDepth === 0) {
            closeParen = pos;
            break;
          }
        }
        pos += 1;
      }
      if (closeParen === -1) {
        return null;
      }
    }

    const rawUrl = text.slice(urlOpen + 1, closeParen);
    return {
      label,
      rawUrl,
      endIndex: closeParen + 1,
    };
  }

  function renderInlineMarkdown(text, depth = 0, options = {}) {
    const fragment = document.createDocumentFragment();
    if (!text) {
      return fragment;
    }
    if (depth >= MAX_MD_INLINE_DEPTH) {
      fragment.appendChild(document.createTextNode(text));
      return fragment;
    }

    const insideLink = Boolean(options && options.insideLink);
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    const linkIndex =
      !insideLink && text.includes("](") && text.includes(")")
        ? indexMarkdownLinkDelimiters(text, runsByLen)
        : null;
    let boldUnavailable = false;
    let italicUnavailable = false;
    let plainBuf = "";
    let i = 0;

    const flushPlain = () => {
      if (plainBuf) {
        fragment.appendChild(document.createTextNode(plainBuf));
        plainBuf = "";
      }
    };

    while (i < text.length) {
      const ch = text[i];

      if (ch === "`") {
        let runEnd = i + 1;
        while (runEnd < text.length && text[runEnd] === "`") {
          runEnd += 1;
        }
        const tickLen = runEnd - i;
        const closePos = findNextBacktickRun(runsByLen, tickLen, runEnd);
        if (closePos !== -1) {
          let codeText = text.slice(runEnd, closePos);
          if (
            codeText.length >= 2 &&
            codeText.startsWith(" ") &&
            codeText.endsWith(" ") &&
            codeText.trim().length > 0
          ) {
            codeText = codeText.slice(1, -1);
          }
          flushPlain();
          fragment.appendChild(el("code", "md-inline-code", codeText));
          i = closePos + tickLen;
          continue;
        }
        plainBuf += text.slice(i, runEnd);
        i = runEnd;
        continue;
      }

      if (ch === "[" && !insideLink && linkIndex !== null) {
        const parsedLink = parseMarkdownLinkAt(text, i, runsByLen, linkIndex);
        if (parsedLink) {
          const classified = classifyMarkdownLinkUrl(parsedLink.rawUrl);
          if (classified) {
            flushPlain();
            if (classified.kind === "external") {
              const linkEl = el("a", "md-link");
              linkEl.href = classified.href;
              linkEl.target = "_blank";
              linkEl.rel = "noopener noreferrer";
              linkEl.appendChild(
                renderInlineMarkdown(parsedLink.label, depth + 1, { insideLink: true })
              );
              fragment.appendChild(linkEl);
            } else if (classified.kind === "file") {
              const chipEl = el("code", "md-inline-code md-file-link");
              setCustomTooltip(chipEl, classified.fullPath);
              chipEl.textContent = formatFileLinkLabel(parsedLink.label);
              fragment.appendChild(chipEl);
            }
            i = parsedLink.endIndex;
            continue;
          }
        }
      }

      if (ch === "*") {
        let runEnd = i + 1;
        while (runEnd < text.length && text[runEnd] === "*") {
          runEnd += 1;
        }
        const runLen = runEnd - i;

        if (runLen >= 4) {
          plainBuf += text.slice(i, runEnd);
          i = runEnd;
          continue;
        }

        if (runLen >= 2 && !boldUnavailable) {
          const afterOpen = i + 2;
          const nextChar = afterOpen < text.length ? text[afterOpen] : "";
          const canOpenBold =
            runLen === 2
              ? Boolean(nextChar) && !/\s/.test(nextChar)
              : afterOpen + 1 < text.length && !/\s/.test(text[afterOpen + 1]);
          if (canOpenBold) {
            const closePos = findClosingBold(text, afterOpen, runsByLen);
            if (closePos !== -1 && closePos > afterOpen) {
              flushPlain();
              const strong = el("strong");
              strong.appendChild(
                renderInlineMarkdown(text.slice(afterOpen, closePos), depth + 1, options)
              );
              fragment.appendChild(strong);
              i = closePos + 2;
              continue;
            }
            boldUnavailable = true;
          }
        }

        if (runLen === 1 && !italicUnavailable) {
          const afterOpen = i + 1;
          const nextChar = afterOpen < text.length ? text[afterOpen] : "";
          const canOpenItalic =
            Boolean(nextChar) && !/\s/.test(nextChar) && !MD_CLOSING_PUNCT_RE.test(nextChar);
          if (canOpenItalic) {
            const closePos = findClosingItalic(text, afterOpen, runsByLen);
            if (closePos !== -1 && closePos > afterOpen) {
              flushPlain();
              const em = el("em");
              em.appendChild(
                renderInlineMarkdown(text.slice(afterOpen, closePos), depth + 1, options)
              );
              fragment.appendChild(em);
              i = closePos + 1;
              continue;
            }
            italicUnavailable = true;
          }
        }

        plainBuf += text.slice(i, runEnd);
        i = runEnd;
        continue;
      }

      plainBuf += ch;
      i += 1;
    }

    flushPlain();
    return fragment;
  }

  function buildMarkdownTable(lines, startIndex) {
    const headerCells = splitMarkdownTableRow(lines[startIndex]);
    const alignments = parseMarkdownTableAlignments(lines[startIndex + 1]) || [];
    const bodyRows = [];

    let idx = startIndex + 2;
    while (idx < lines.length) {
      const line = lines[idx];
      if (
        !line.trim() ||
        !line.includes("|") ||
        MD_FENCE_OPEN_RE.test(line) ||
        MD_HEADING_RE.test(line) ||
        MD_HR_RE.test(line) ||
        MD_BLOCKQUOTE_RE.test(line) ||
        parseMarkdownListItem(line) !== null
      ) {
        break;
      }
      bodyRows.push(splitMarkdownTableRow(line));
      idx += 1;
    }

    let colCount = Math.max(headerCells.length, alignments.length);
    for (const row of bodyRows) {
      if (row.length > colCount) {
        colCount = row.length;
      }
    }

    const wrap = el("div", "md-table-wrap");
    const table = el("table", "md-table");

    const thead = el("thead");
    const headRow = el("tr");
    for (let c = 0; c < colCount; c += 1) {
      const align = alignments[c] || null;
      const th = el("th", align ? `md-align-${align}` : "");
      th.scope = "col";
      if (align) {
        th.style.textAlign = align;
      }
      th.appendChild(renderInlineMarkdown(c < headerCells.length ? headerCells[c] : ""));
      headRow.appendChild(th);
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el("tbody");
    for (const row of bodyRows) {
      const tr = el("tr");
      for (let c = 0; c < colCount; c += 1) {
        const align = alignments[c] || null;
        const td = el("td", align ? `md-align-${align}` : "");
        if (align) {
          td.style.textAlign = align;
        }
        td.appendChild(renderInlineMarkdown(c < row.length ? row[c] : ""));
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    wrap.appendChild(table);

    return { element: wrap, nextIndex: idx };
  }

  function buildMarkdownList(lines, startIndex, baseIndent, depth) {
    const firstItem = parseMarkdownListItem(lines[startIndex]);
    const listType = firstItem.type;
    const listEl = el(listType, listType === "ul" ? "md-list md-ul" : "md-list md-ol");
    if (listType === "ol" && firstItem.start !== 1) {
      listEl.start = firstItem.start;
    }

    let idx = startIndex;
    let lastLi = null;
    let lastLabelTarget = null;

    while (idx < lines.length) {
      if (!lines[idx].trim()) {
        let lookahead = idx + 1;
        while (lookahead < lines.length && !lines[lookahead].trim()) {
          lookahead += 1;
        }
        if (lookahead >= lines.length) {
          idx = lookahead;
          break;
        }
        const nextItem = parseMarkdownListItem(lines[lookahead]);
        if (
          nextItem &&
          (nextItem.indent > baseIndent ||
            (nextItem.indent === baseIndent && nextItem.type === listType))
        ) {
          idx = lookahead;
          continue;
        }
        break;
      }

      const item = parseMarkdownListItem(lines[idx]);
      if (!item) {
        break;
      }
      if (item.indent < baseIndent) {
        break;
      }
      if (item.indent > baseIndent) {
        if (lastLi && depth < MAX_MD_BLOCK_DEPTH) {
          const nested = buildMarkdownList(lines, idx, item.indent, depth + 1);
          lastLi.appendChild(nested.element);
          idx = nested.nextIndex;
          continue;
        }
        break;
      }
      if (item.type !== listType) {
        break;
      }

      const li = el("li");
      let labelTarget = li;
      if (listType === "ul") {
        const taskMatch = MD_TASK_ITEM_RE.exec(item.content);
        if (taskMatch) {
          const isChecked = taskMatch[1].toLowerCase() === "x";
          li.className = "md-task-item";
          const checkbox = document.createElement("input");
          checkbox.type = "checkbox";
          checkbox.className = "md-task-checkbox";
          checkbox.disabled = true;
          checkbox.checked = isChecked;
          checkbox.tabIndex = -1;
          checkbox.setAttribute("aria-label", isChecked ? "Completed task" : "Incomplete task");
          li.appendChild(checkbox);

          const labelSpan = el("span", "md-task-label");
          labelSpan.appendChild(renderInlineMarkdown(taskMatch[2] || ""));
          li.appendChild(labelSpan);
          labelTarget = labelSpan;
        } else {
          li.appendChild(renderInlineMarkdown(item.content));
        }
      } else {
        li.appendChild(renderInlineMarkdown(item.content));
      }

      listEl.appendChild(li);
      lastLi = li;
      lastLabelTarget = labelTarget;
      idx += 1;

      while (idx < lines.length) {
        const contLine = lines[idx];
        if (!contLine.trim()) {
          break;
        }
        if (
          parseMarkdownListItem(contLine) !== null ||
          MD_FENCE_OPEN_RE.test(contLine) ||
          MD_HEADING_RE.test(contLine) ||
          MD_HR_RE.test(contLine) ||
          MD_BLOCKQUOTE_RE.test(contLine) ||
          isMarkdownTableStart(lines, idx)
        ) {
          break;
        }
        const leadingMatch = /^([ \t]*)/.exec(contLine);
        const contIndent = leadingMatch ? measureMarkdownIndent(leadingMatch[1]) : 0;
        if (contIndent > baseIndent) {
          lastLabelTarget.appendChild(document.createTextNode(" "));
          lastLabelTarget.appendChild(renderInlineMarkdown(contLine.trim()));
          idx += 1;
        } else {
          break;
        }
      }
    }

    return { element: listEl, nextIndex: idx };
  }

  function parseMarkdownBlocks(lines, depth = 0) {
    const fragment = document.createDocumentFragment();
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];

      if (!line.trim()) {
        i += 1;
        continue;
      }

      const fenceMatch = MD_FENCE_OPEN_RE.exec(line);
      if (fenceMatch) {
        const fenceLen = fenceMatch[1].length;
        const langToken = fenceMatch[2].trim().split(/\s+/)[0] || "";
        const codeLines = [];
        i += 1;
        while (i < lines.length) {
          const closeMatch = MD_FENCE_CLOSE_RE.exec(lines[i]);
          if (closeMatch && closeMatch[1].length >= fenceLen) {
            i += 1;
            break;
          }
          codeLines.push(lines[i]);
          i += 1;
        }
        const pre = el("pre", "md-code-block");
        const code = el("code");
        if (langToken) {
          pre.setAttribute("data-lang", langToken);
          code.setAttribute("data-lang", langToken);
        }
        code.textContent = codeLines.join("\n");
        pre.appendChild(code);
        fragment.appendChild(pre);
        continue;
      }

      const headingMatch = MD_HEADING_RE.exec(line);
      if (headingMatch) {
        const level = Math.min(6, Math.max(1, headingMatch[1].length));
        const rawHeading = (headingMatch[2] || "").replace(/\s+#+\s*$/, "").trim();
        const headingEl = el(`h${level}`, `md-h${level}`);
        headingEl.appendChild(renderInlineMarkdown(rawHeading));
        fragment.appendChild(headingEl);
        i += 1;
        continue;
      }

      if (MD_HR_RE.test(line)) {
        fragment.appendChild(el("hr", "md-hr"));
        i += 1;
        continue;
      }

      if (MD_BLOCKQUOTE_RE.test(line)) {
        const quoteLines = [];
        while (i < lines.length) {
          const quoteMatch = MD_BLOCKQUOTE_RE.exec(lines[i]);
          if (!quoteMatch) {
            break;
          }
          quoteLines.push(quoteMatch[1]);
          i += 1;
        }
        const blockquote = el("blockquote", "md-blockquote");
        if (depth < MAX_MD_BLOCK_DEPTH) {
          blockquote.appendChild(parseMarkdownBlocks(quoteLines, depth + 1));
        } else {
          const fallbackP = el("p");
          fallbackP.appendChild(renderInlineMarkdown(quoteLines.join(" ")));
          blockquote.appendChild(fallbackP);
        }
        fragment.appendChild(blockquote);
        continue;
      }

      if (isMarkdownTableStart(lines, i)) {
        const parsedTable = buildMarkdownTable(lines, i);
        fragment.appendChild(parsedTable.element);
        i = parsedTable.nextIndex;
        continue;
      }

      const listItem = parseMarkdownListItem(line);
      if (listItem) {
        const parsedList = buildMarkdownList(lines, i, listItem.indent, depth);
        fragment.appendChild(parsedList.element);
        i = parsedList.nextIndex;
        continue;
      }

      const paragraphLines = [line.trim()];
      i += 1;
      while (i < lines.length && !isMarkdownBlockBoundary(lines, i)) {
        paragraphLines.push(lines[i].trim());
        i += 1;
      }
      const p = el("p");
      p.appendChild(renderInlineMarkdown(paragraphLines.join(" ")));
      fragment.appendChild(p);
    }

    return fragment;
  }

  function renderMarkdownToFragment(markdownText, emptyFallback) {
    const normalized = normalizeMarkdownInput(markdownText);
    if (!normalized.trim()) {
      const emptyFrag = document.createDocumentFragment();
      const fallbackText = emptyFallback === undefined ? "(Empty file)" : String(emptyFallback);
      emptyFrag.appendChild(el("p", "md-empty", fallbackText));
      return emptyFrag;
    }
    const lines = normalized.split("\n");
    return parseMarkdownBlocks(lines, 0);
  }

  function createArtifactPreviewElement(artifact, mode) {
    const normalizedMode = mode === "raw" ? "raw" : "rendered";
    const normalizedText = normalizeMarkdownInput(artifact ? artifact.preview : "");
    const projectName = artifact && artifact.project ? String(artifact.project) : "";
    if (normalizedMode === "raw") {
      const pre = el(
        "pre",
        "artifact-preview artifact-preview-raw mono",
        normalizedText.trim() ? normalizedText : "(Empty file)"
      );
      pre.setAttribute("data-preview-mode", "raw");
      pre.setAttribute("data-artifact-project", projectName);
      return pre;
    }
    const rendered = el("div", "artifact-preview artifact-preview-rendered md-preview");
    rendered.setAttribute("data-preview-mode", "rendered");
    rendered.setAttribute("data-artifact-project", projectName);
    rendered.appendChild(renderMarkdownToFragment(normalizedText));
    return rendered;
  }

  function nonEmptyString(value) {
    return typeof value === "string" ? value.trim() : "";
  }

  function formatElapsedFromIso(isoString, nowMs = Date.now()) {
    const startedMs = parseStrictIsoTimestampMs(isoString);
    if (startedMs === null || !Number.isFinite(nowMs)) {
      return "—";
    }
    const elapsedSeconds = Math.max(0, Math.floor((nowMs - startedMs) / 1000));
    return formatDuration(elapsedSeconds);
  }

  function resolvePositiveInt(value) {
    return typeof value === "number" && Number.isInteger(value) && value >= 1 ? value : null;
  }

  function findCrewRunInStateForActiveCrew(crew) {
    const runs =
      state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
    const targetKey =
      typeof normalizeTicketKey === "function"
        ? normalizeTicketKey(crew && crew.ticket_key)
        : nonEmptyString(crew && crew.ticket_key).toUpperCase();
    if (!targetKey) {
      return null;
    }
    const keyOf = (item) =>
      typeof normalizeTicketKey === "function"
        ? normalizeTicketKey(item && item.ticket_key)
        : nonEmptyString(item && item.ticket_key).toUpperCase();
    return (
      runs.find((run) => run && run.status === "running" && keyOf(run) === targetKey) ||
      runs.find((run) => run && keyOf(run) === targetKey) ||
      null
    );
  }

  function resolveAgentRunningStartedAt(crew, matchedRun) {
    const candidates = [
      crew && crew.started_at,
      crew && crew.stage_started_at,
      matchedRun && matchedRun.started_at,
      matchedRun && matchedRun.stage_started_at,
    ];
    for (const candidate of candidates) {
      if (typeof candidate === "string" && parseStrictIsoTimestampMs(candidate) !== null) {
        return candidate.trim();
      }
    }
    return null;
  }

  function formatAgentRunningStageLabel(role, crew) {
    const normalizedRole = String(role || "").trim().toLowerCase();
    const rawStage =
      crew && typeof crew.stage === "string" ? crew.stage.trim().toUpperCase() : "";
    const cycle = resolvePositiveInt(crew && crew.cycle);
    const maxCycles = resolvePositiveInt(crew && crew.max_cycles);
    const cycleSuffix =
      cycle !== null ? (maxCycles !== null ? ` · C${cycle}/${maxCycles}` : ` · C${cycle}`) : "";

    if (normalizedRole === "boss") {
      if (rawStage === "RESEARCH") {
        return "Boss · Research";
      }
      if (rawStage === "BOSS-PLAN") {
        return "Boss · Plan";
      }
      if (rawStage === "BOSS-SHIP") {
        return "Boss · Ship";
      }
      return "Boss";
    }
    if (normalizedRole === "ui-designer") {
      return "UI-Designer";
    }
    if (normalizedRole === "dev") {
      return `Dev${cycleSuffix}`;
    }
    if (normalizedRole === "qa") {
      return `QA${cycleSuffix}`;
    }
    if (normalizedRole === "ui-grader") {
      return `UI-Grader${cycleSuffix}`;
    }
    return "Active";
  }

  function getMountedAgentElapsedNodes() {
    const found = [];
    const seen = new Set();
    const collectFromRoot = (root) => {
      if (!root || typeof root.querySelectorAll !== "function") {
        return;
      }
      const nodes = root.querySelectorAll(".agent-running-elapsed");
      if (!nodes) {
        return;
      }
      for (const node of Array.from(nodes)) {
        if (!node || seen.has(node) || typeof node.getAttribute !== "function") {
          continue;
        }
        const iso = node.getAttribute("data-started-at");
        if (parseStrictIsoTimestampMs(iso) !== null) {
          seen.add(node);
          found.push(node);
        }
      }
    };
    if (els.agentContainers) {
      for (const container of Object.values(els.agentContainers)) {
        collectFromRoot(container);
      }
    }
    if (found.length === 0 && typeof document.querySelectorAll === "function") {
      collectFromRoot(document);
    }
    return found;
  }

  function stopAgentElapsedTicker() {
    if (state.agentElapsedTimerId !== null) {
      if (typeof window.clearInterval === "function") {
        window.clearInterval(state.agentElapsedTimerId);
      }
      state.agentElapsedTimerId = null;
    }
  }

  function tickAgentRunningElapsed() {
    const nodes = getMountedAgentElapsedNodes();
    if (nodes.length === 0) {
      stopAgentElapsedTicker();
      return;
    }
    const nowMs = Date.now();
    for (const node of nodes) {
      const iso = node.getAttribute("data-started-at");
      const nextText = formatElapsedFromIso(iso, nowMs);
      if (node.textContent !== nextText) {
        node.textContent = nextText;
      }
    }
  }

  function syncAgentElapsedTicker() {
    const nodes = getMountedAgentElapsedNodes();
    if (nodes.length === 0) {
      stopAgentElapsedTicker();
      return;
    }
    if (state.agentElapsedTimerId === null && typeof window.setInterval === "function") {
      state.agentElapsedTimerId = window.setInterval(tickAgentRunningElapsed, 1000);
    }
  }

  function buildAgentRunningStrip(agent, activeCrews) {
    const slotKey = (crewId) => {
      if (typeof crewSlotSortKey === "function") {
        return crewSlotSortKey(crewId);
      }
      if (typeof crewId !== "string") {
        return 999;
      }
      const m = crewId.trim().match(/^crew\s+([1-9]\d*)$/i);
      return m ? Number(m[1]) : 999;
    };
    const normKey = (key) =>
      typeof normalizeTicketKey === "function"
        ? normalizeTicketKey(key)
        : nonEmptyString(key).toUpperCase();

    const sortedCrews = [...activeCrews].sort((a, b) => {
      const slotDiff = slotKey(a.crew_id) - slotKey(b.crew_id);
      if (slotDiff !== 0) {
        return slotDiff;
      }
      return normKey(a.ticket_key).localeCompare(normKey(b.ticket_key));
    });

    const strip = el("div", "agent-running-strip");
    strip.setAttribute("role", "region");
    strip.setAttribute("aria-label", `Currently running crews for ${agent.label || agent.role}`);

    const header = el("div", "agent-running-header");
    const kicker = el("span", "agent-running-kicker");
    const liveDot = el("span", "agent-running-live-dot");
    liveDot.setAttribute("aria-hidden", "true");
    kicker.appendChild(liveDot);
    kicker.appendChild(el("span", "", "Currently Running"));
    header.appendChild(kicker);

    const hint = el("span", "agent-running-hint");
    hint.appendChild(
      el(
        "span",
        "agent-running-count",
        `${sortedCrews.length} active crew${sortedCrews.length === 1 ? "" : "s"}`
      )
    );
    hint.appendChild(el("span", "agent-running-hint-suffix", " · Click to inspect in Boss"));
    header.appendChild(hint);
    strip.appendChild(header);

    const list = el("div", "agent-running-list");
    const nowMs = Date.now();

    for (const crew of sortedCrews) {
      const ticketKey = String(crew.ticket_key).trim();
      const slotLabel =
        typeof crew.crew_id === "string" && crew.crew_id.trim() ? crew.crew_id.trim() : "Crew";
      const matchedTicket =
        typeof findTicketInListForRun === "function"
          ? findTicketInListForRun({
              ticket_key: ticketKey,
              ticket_id: crew.ticket_id,
            })
          : null;
      const matchedRun = findCrewRunInStateForActiveCrew(crew);

      const resolvedTitle =
        nonEmptyString(crew.title) ||
        nonEmptyString(matchedTicket && matchedTicket.title) ||
        nonEmptyString(matchedRun && matchedRun.title) ||
        ticketKey;
      const resolvedProject =
        nonEmptyString(crew.project) ||
        nonEmptyString(matchedTicket && matchedTicket.project) ||
        nonEmptyString(matchedRun && matchedRun.project);
      const resolvedBranch =
        nonEmptyString(crew.branch) ||
        nonEmptyString(matchedTicket && matchedTicket.branch) ||
        nonEmptyString(matchedRun && matchedRun.branch);
      const resolvedTicketId =
        typeof crew.ticket_id === "number" && Number.isInteger(crew.ticket_id)
          ? crew.ticket_id
          : matchedTicket && matchedTicket.id !== null && matchedTicket.id !== undefined
            ? matchedTicket.id
            : matchedRun && matchedRun.ticket_id !== null && matchedRun.ticket_id !== undefined
              ? matchedRun.ticket_id
              : null;
      const resolvedSource = crew.source || (matchedRun ? matchedRun.source : null);
      const resolvedStartedAt = resolveAgentRunningStartedAt(crew, matchedRun);
      const validMaxCycles = resolvePositiveInt(crew.max_cycles);
      const stageLabel = formatAgentRunningStageLabel(agent.role, crew);
      const elapsedText = resolvedStartedAt ? formatElapsedFromIso(resolvedStartedAt, nowMs) : "—";
      const rawStage = typeof crew.stage === "string" && crew.stage.trim() ? crew.stage.trim() : "";

      const rowBtn = el("button", "agent-running-row");
      rowBtn.type = "button";
      rowBtn.setAttribute("data-ticket-key", ticketKey);
      rowBtn.setAttribute("data-crew-slot", slotLabel);

      const tipLines = [
        resolvedTitle && resolvedTitle !== ticketKey ? `${ticketKey}: ${resolvedTitle}` : ticketKey,
      ];
      const sourceLabel =
        typeof formatCrewSourceLabel === "function"
          ? formatCrewSourceLabel(resolvedSource)
          : resolvedSource === "autopilot"
            ? "Autopilot"
            : resolvedSource === "ui"
              ? "Boss UI"
              : "CLI";
      const originLine = [slotLabel, sourceLabel];
      if (rawStage) {
        originLine.push(rawStage);
      }
      tipLines.push(originLine.join(" · "));
      if (resolvedBranch) {
        tipLines.push(`Branch: ${resolvedBranch}`);
      }
      if (resolvedStartedAt) {
        tipLines.push(`Started: ${formatTimestamp(resolvedStartedAt)}`);
      }
      const ariaParts = [slotLabel, ticketKey];
      if (resolvedTitle && resolvedTitle !== ticketKey) {
        ariaParts.push(resolvedTitle);
      }
      ariaParts.push(stageLabel);
      if (elapsedText && elapsedText !== "—") {
        ariaParts.push(`elapsed ${elapsedText}`);
      }
      setCustomTooltip(rowBtn, tipLines.join("\n"), `${ariaParts.join(", ")} — open in Boss tab`);

      const rowTop = el("div", "agent-running-row-top");
      const badges = el("div", "agent-running-badges");
      badges.appendChild(el("span", "badge badge-info is-live-running", slotLabel));
      badges.appendChild(el("span", "badge badge-neutral mono agent-running-key", ticketKey));
      rowTop.appendChild(badges);

      rowTop.appendChild(el("span", "agent-running-title", resolvedTitle));

      const telemetry = el("div", "agent-running-telemetry");
      telemetry.appendChild(el("span", "agent-running-stage", stageLabel));

      const elapsedEl = el("span", "agent-running-elapsed mono", elapsedText);
      if (resolvedStartedAt) {
        elapsedEl.setAttribute("data-started-at", resolvedStartedAt);
      }
      telemetry.appendChild(elapsedEl);

      const jumpCue = el("span", "agent-running-jump");
      jumpCue.setAttribute("aria-hidden", "true");
      jumpCue.appendChild(el("span", "agent-running-jump-label", "Boss"));
      jumpCue.appendChild(el("span", "agent-running-jump-arrow", "→"));
      telemetry.appendChild(jumpCue);

      rowTop.appendChild(telemetry);
      rowBtn.appendChild(rowTop);

      if (resolvedProject || resolvedBranch) {
        const metaRow = el("div", "agent-running-meta");
        if (resolvedProject) {
          metaRow.appendChild(el("span", "agent-running-project mono", resolvedProject));
        }
        if (resolvedProject && resolvedBranch) {
          const sep = el("span", "agent-running-meta-sep", "·");
          sep.setAttribute("aria-hidden", "true");
          metaRow.appendChild(sep);
        }
        if (resolvedBranch) {
          metaRow.appendChild(el("span", "agent-running-branch mono", resolvedBranch));
        }
        rowBtn.appendChild(metaRow);
      }

      const runObj = {
        ticket_id: resolvedTicketId,
        ticket_key: ticketKey,
        project: resolvedProject,
        crew_id: slotLabel,
        title: resolvedTitle,
        branch: resolvedBranch || null,
        stage: rawStage || null,
        cycle: resolvePositiveInt(crew.cycle),
        max_cycles: validMaxCycles,
        source: resolvedSource,
        started_at: resolvedStartedAt,
        stage_started_at:
          typeof crew.stage_started_at === "string" && crew.stage_started_at.trim()
            ? crew.stage_started_at.trim()
            : null,
      };
      rowBtn.addEventListener("click", () => {
        if (typeof hideDarkTooltip === "function") {
          hideDarkTooltip();
        }
        if (typeof setActiveTab === "function") {
          setActiveTab("boss");
        }
        if (typeof selectBossTicketByRun === "function") {
          void selectBossTicketByRun(runObj, { openMobileDetail: true, scrollToDetail: true });
        }
      });

      list.appendChild(rowBtn);
    }

    strip.appendChild(list);
    return strip;
  }

  function renderAgentView(agent, options) {
    const container = els.agentContainers[agent.role];
    if (!container) {
      return;
    }

    const resetPreviewScroll = Boolean(options && options.resetPreviewScroll);
    if (state.latestAgentByRole) {
      state.latestAgentByRole[agent.role] = agent;
    }

    const swapChildren =
      typeof replaceNodeChildren === "function"
        ? replaceNodeChildren
        : (target, ...nodes) => {
            if (!target) {
              return;
            }
            if (typeof target.replaceChildren === "function") {
              target.replaceChildren(...nodes);
            } else {
              clearNode(target);
              for (const child of nodes) {
                if (child !== null && child !== undefined) {
                  const tag =
                    typeof child.tagName === "string" ? child.tagName.toUpperCase() : "";
                  if (
                    (child.nodeType === 11 ||
                      tag === "FRAGMENT" ||
                      tag === "#FRAGMENT" ||
                      tag === "#FRAG") &&
                    Array.isArray(child.children)
                  ) {
                    for (const kid of child.children.slice()) {
                      target.appendChild(kid);
                    }
                  } else {
                    target.appendChild(child);
                  }
                }
              }
            }
          };

    const findDirectChildByClass = (parent, className) => {
      if (!parent) {
        return null;
      }
      const list = parent.children || parent.childNodes || [];
      for (let i = 0; i < list.length; i += 1) {
        const child = list[i];
        if (child && child.classList && child.classList.contains(className)) {
          return child;
        }
      }
      return null;
    };

    const computePreviewFp = (artifact, mode) => {
      if (typeof buildArtifactPreviewFingerprint === "function") {
        return buildArtifactPreviewFingerprint(artifact, mode);
      }
      if (!artifact) {
        return "empty";
      }
      return [
        artifact.project || "",
        mode === "raw" ? "raw" : "rendered",
        artifact.updated_at || "",
        artifact.error || "",
        artifact.truncated ? "1" : "0",
        artifact.relative_path || "",
        artifact.line_count ?? "",
        artifact.size_bytes ?? "",
        artifact.preview || "",
      ].join("\u0000");
    };

    const existingSummaryPanel = findDirectChildByClass(container, "agent-summary-panel");
    const existingSubviewBar = findDirectChildByClass(container, "agent-subview-bar");
    const existingArtifactPanel = findDirectChildByClass(container, "agent-artifact-panel");
    const existingActivityPanel = findDirectChildByClass(container, "agent-activity-panel");
    const hasLiveScaffold = Boolean(
      existingSummaryPanel &&
        existingSubviewBar &&
        existingArtifactPanel &&
        existingActivityPanel &&
        container._agentScaffold
    );

    const existingArtifactHeader = existingArtifactPanel
      ? findDirectChildByClass(existingArtifactPanel, "panel-header")
      : null;
    const existingArtifactBody = existingArtifactPanel
      ? findDirectChildByClass(existingArtifactPanel, "panel-body")
      : null;

    let existingPreview = existingArtifactBody
      ? findDirectChildByClass(existingArtifactBody, "artifact-preview")
      : null;
    if (!existingPreview && typeof container.querySelector === "function") {
      existingPreview = container.querySelector(".artifact-preview");
    }

    let prevPreviewState = null;
    if (existingPreview) {
      prevPreviewState = {
        project:
          typeof existingPreview.getAttribute === "function"
            ? existingPreview.getAttribute("data-artifact-project") || ""
            : "",
        mode:
          typeof existingPreview.getAttribute === "function"
            ? existingPreview.getAttribute("data-preview-mode") || ""
            : "",
        scrollTop:
          typeof existingPreview.scrollTop === "number" &&
          Number.isFinite(existingPreview.scrollTop)
            ? existingPreview.scrollTop
            : 0,
        scrollLeft:
          typeof existingPreview.scrollLeft === "number" &&
          Number.isFinite(existingPreview.scrollLeft)
            ? existingPreview.scrollLeft
            : 0,
      };
    }

    let prevActivityTableScrollTop = 0;
    let prevActivityTableScrollLeft = 0;
    let prevActivityWorkloadsScrollTop =
      state.workloadScrollTop &&
      typeof state.workloadScrollTop[agent.role] === "number" &&
      Number.isFinite(state.workloadScrollTop[agent.role])
        ? state.workloadScrollTop[agent.role]
        : 0;
    let prevActivityWorkloadsScrollLeft = 0;
    if (existingActivityPanel && typeof existingActivityPanel.querySelector === "function") {
      const existingTableScroll = existingActivityPanel.querySelector(".table-scroll");
      if (existingTableScroll) {
        prevActivityTableScrollTop =
          typeof existingTableScroll.scrollTop === "number" &&
          Number.isFinite(existingTableScroll.scrollTop)
            ? existingTableScroll.scrollTop
            : 0;
        prevActivityTableScrollLeft =
          typeof existingTableScroll.scrollLeft === "number" &&
          Number.isFinite(existingTableScroll.scrollLeft)
            ? existingTableScroll.scrollLeft
            : 0;
      }
      const existingWorkloadsList =
        existingActivityPanel.querySelector(".agent-workloads-list") ||
        existingActivityPanel.querySelector(".workloads-list");
      if (existingWorkloadsList) {
        const agentTabPanel = els.tabPanels && els.tabPanels[agent.role];
        const isAgentTabVisible =
          state.activeTab === agent.role && (!agentTabPanel || !agentTabPanel.hidden);
        const wasActivityVisible = isAgentTabVisible && !existingActivityPanel.hidden;
        if (
          typeof existingWorkloadsList.scrollTop === "number" &&
          Number.isFinite(existingWorkloadsList.scrollTop) &&
          (wasActivityVisible || existingWorkloadsList.scrollTop > 0)
        ) {
          prevActivityWorkloadsScrollTop = existingWorkloadsList.scrollTop;
          if (state.workloadScrollTop) {
            state.workloadScrollTop[agent.role] = prevActivityWorkloadsScrollTop;
          }
        }
        prevActivityWorkloadsScrollLeft =
          typeof existingWorkloadsList.scrollLeft === "number" &&
          Number.isFinite(existingWorkloadsList.scrollLeft)
            ? existingWorkloadsList.scrollLeft
            : 0;
      }
    }

    if (state.workloadLatestAgentPayloads) {
      state.workloadLatestAgentPayloads[agent.role] = agent;
    }

    const tabBadge = els.tabStatusBadges[agent.role];
    const badgeMeta = agentStatusBadgeMeta(agent);
    if (tabBadge) {
      tabBadge.textContent = badgeMeta.label;
      tabBadge.className = `badge badge-${badgeMeta.variant} tab-badge${badgeMeta.isLive ? " is-live-running" : ""}`;
      setCustomTooltip(tabBadge, badgeMeta.title || null);
    }

    if (agent.role === "boss" && els.bossAgentDetailsMeta) {
      const ratePart =
        agent.success_rate_percent !== null ? formatPercent(agent.success_rate_percent) : "N/A";
      els.bossAgentDetailsMeta.textContent = `${agent.total_runs} runs · ${ratePart} · ${agent.artifact_filename}`;
    }

    const allRuns = Array.isArray(agent.runs) ? agent.runs.filter(Boolean) : [];
    const historyRuns =
      allRuns.length > 0
        ? allRuns
        : agent.latest_run && typeof agent.latest_run === "object"
          ? [agent.latest_run]
          : [];
    const resolvedLatestRun =
      agent.latest_run && typeof agent.latest_run === "object"
        ? agent.latest_run
        : historyRuns[0] || null;
    const resolvedIdleStatus =
      agent.latest_status || (historyRuns[0] ? historyRuns[0].status : null);
    const activeView = getAgentActiveView(agent.role);
    const isReportView = activeView === "report";
    const activeProcesses = Array.isArray(agent.active_processes) ? agent.active_processes : [];
    const activeContainers = Array.isArray(agent.active_containers) ? agent.active_containers : [];
    const activeWorkloads = [
      ...activeProcesses.map((proc) => ({ kind: "process", data: proc })),
      ...activeContainers.map((containerItem) => ({ kind: "container", data: containerItem })),
    ];
    const activeCount = activeWorkloads.length;

    const runCount = Number.isFinite(agent.total_runs) ? agent.total_runs : historyRuns.length;
    const reportLabel = getAgentReportLabel(agent);
    const roleKey = String(agent.role || "agent");
    const reportTabId = `agent-${roleKey}-tab-report`;
    const historyTabId = `agent-${roleKey}-tab-history`;
    const reportPanelId = `agent-${roleKey}-panel-report`;
    const historyPanelId = `agent-${roleKey}-panel-history`;

    // Window 1: Agent Summary & Latest Activity
    const summaryPanel = hasLiveScaffold
      ? existingSummaryPanel
      : el("section", "panel agent-summary-panel");
    const summaryHeader = el("div", "panel-header");
    const titleWrap = el("div", "panel-title-wrap");
    titleWrap.appendChild(el("h2", "panel-title", `${agent.label} Agent`));
    titleWrap.appendChild(
      el(
        "span",
        "panel-meta mono",
        agent.description
          ? `${agent.artifact_filename} · ${agent.description}`
          : agent.artifact_filename
      )
    );
    summaryHeader.appendChild(titleWrap);

    const activeCrews = Array.isArray(agent.active_crews)
      ? agent.active_crews.filter(
          (item) =>
            item &&
            typeof item === "object" &&
            typeof item.ticket_key === "string" &&
            item.ticket_key.trim().length > 0
        )
      : [];

    const headerBadges = el("div", "workspace-badges agent-summary-status");
    if (agent.is_running) {
      if (activeCrews.length >= 2) {
        const liveContextEl = el("span", "agent-live-context mono");
        const crewSegments = activeCrews
          .map((crew) => {
            let stageToken = "";
            const stageUpper =
              typeof crew.stage === "string" ? crew.stage.trim().toUpperCase() : "";
            if (crew.cycle !== null && crew.cycle !== undefined) {
              stageToken = `C${crew.cycle}`;
            } else if (stageUpper === "RESEARCH") {
              stageToken = "Research";
            } else if (stageUpper === "BOSS-PLAN") {
              stageToken = "Plan";
            } else if (stageUpper === "BOSS-SHIP") {
              stageToken = "Ship";
            } else if (stageUpper === "UI-DESIGNER") {
              stageToken = "Design";
            } else if (crew.stage) {
              stageToken = String(crew.stage).trim();
            }
            return [
              crew.crew_id && String(crew.crew_id).trim(),
              String(crew.ticket_key).trim(),
              stageToken,
            ]
              .filter(Boolean)
              .join(" · ");
          })
          .filter(Boolean);
        if (activeCount > 0) {
          crewSegments.push(`${activeCount} active workload${activeCount === 1 ? "" : "s"}`);
        }
        crewSegments.forEach((seg, idx) => {
          if (idx > 0) {
            const sep = el("span", "agent-live-context-sep", "|");
            sep.setAttribute("aria-hidden", "true");
            liveContextEl.appendChild(sep);
          }
          liveContextEl.appendChild(el("span", "agent-live-context-item", seg));
        });
        if (crewSegments.length > 0) {
          if (typeof setCustomTooltip === "function") {
            const fullCrewCtx = crewSegments.join(" | ");
            setCustomTooltip(
              liveContextEl,
              fullCrewCtx.length > 160 ? `${fullCrewCtx.slice(0, 159)}…` : fullCrewCtx
            );
          }
          headerBadges.appendChild(liveContextEl);
        }
      } else {
        const liveContextText = formatAgentLiveContext(agent, activeCount);
        if (liveContextText) {
          const liveContextEl = el("span", "agent-live-context mono", liveContextText);
          if (typeof setCustomTooltip === "function") {
            setCustomTooltip(
              liveContextEl,
              liveContextText.length > 160 ? `${liveContextText.slice(0, 159)}…` : liveContextText
            );
          }
          headerBadges.appendChild(liveContextEl);
        }
      }
      const liveBadge = el("span", "badge badge-info is-live-running", badgeMeta.label);
      if (badgeMeta.title) {
        setCustomTooltip(liveBadge, badgeMeta.title);
      }
      headerBadges.appendChild(liveBadge);
    } else if (resolvedIdleStatus) {
      headerBadges.appendChild(
        el(
          "span",
          `badge badge-${runStatusBadgeVariant(resolvedIdleStatus)}`,
          String(resolvedIdleStatus).toUpperCase()
        )
      );
    } else {
      headerBadges.appendChild(el("span", "badge badge-neutral", "Idle"));
    }
    summaryHeader.appendChild(headerBadges);

    const summaryBody = el("div", "panel-body agent-summary-body");

    const workloadCountLabel =
      activeCount > 0 ? `${activeCount} active workload${activeCount === 1 ? "" : "s"}` : "";
    let successRateSub = "No active workloads";
    if (agent.is_running) {
      if (activeCrews.length >= 2) {
        const crewsLabel = `${activeCrews.length} active crews`;
        successRateSub = workloadCountLabel
          ? `${crewsLabel} · ${workloadCountLabel}`
          : crewsLabel;
      } else if (agent.active_stage && workloadCountLabel) {
        successRateSub = `${agent.active_stage} · ${workloadCountLabel}`;
      } else if (workloadCountLabel) {
        successRateSub = workloadCountLabel;
      } else if (agent.active_stage) {
        successRateSub = `Active · ${agent.active_stage}`;
      } else {
        successRateSub = "Active";
      }
    } else if (workloadCountLabel) {
      successRateSub = workloadCountLabel;
    }

    const projectCounts = Object.create(null);
    let lastPassRun = null;
    let lastFailRun = null;
    for (const runItem of historyRuns) {
      if (runItem && runItem.project) {
        projectCounts[runItem.project] = (projectCounts[runItem.project] || 0) + 1;
      }
      const stLower = String((runItem && runItem.status) || "").trim().toLowerCase();
      if (!lastPassRun && (stLower === "ok" || stLower === "pass")) {
        lastPassRun = runItem;
      }
      if (!lastFailRun && (stLower === "fail" || stLower === "error" || stLower === "failed")) {
        lastFailRun = runItem;
      }
    }
    const topProjectsSummary = Object.entries(projectCounts)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 3)
      .map(([proj, cnt]) => `${proj} (${cnt})`)
      .join(", ");
    const latestRunTs = resolvedLatestRun && resolvedLatestRun.ts ? formatTimestamp(resolvedLatestRun.ts) : "";
    const totalRunsTipParts = [];
    if (topProjectsSummary) {
      totalRunsTipParts.push(`By project: ${topProjectsSummary}`);
    }
    if (latestRunTs) {
      totalRunsTipParts.push(`Latest run: ${latestRunTs}`);
    }
    if (agent.other_count > 0) {
      totalRunsTipParts.push(`Other statuses: ${agent.other_count}`);
    }

    const okPassTotal = agent.ok_count + agent.pass_count;
    const okPassTipParts = [`OK: ${agent.ok_count} · Pass: ${agent.pass_count}`];
    if (lastPassRun) {
      okPassTipParts.push(
        `Last pass: ${lastPassRun.project || "—"} · ${formatTimestamp(lastPassRun.ts)}`
      );
    }

    const failTipParts = [];
    if (agent.fail_count > 0 && lastFailRun) {
      failTipParts.push(
        `Last fail: ${lastFailRun.project || "—"} · ${formatTimestamp(lastFailRun.ts)}`
      );
      if (lastFailRun.notes) {
        const cleanNote = String(lastFailRun.notes).replace(/\s+/g, " ").trim();
        failTipParts.push(cleanNote.length > 90 ? `${cleanNote.slice(0, 89)}…` : cleanNote);
      }
    } else if (agent.fail_count === 0) {
      failTipParts.push("No failed or error runs recorded");
    }

    const successTipParts = [
      agent.total_runs > 0
        ? `${okPassTotal}/${agent.total_runs} passed (${agent.success_rate_percent !== null ? formatPercent(agent.success_rate_percent) : "N/A"})`
        : "No telemetry runs recorded yet",
    ];
    if (activeCrews.length > 0) {
      successTipParts.push(
        `Live: ${activeCrews.map((c) => `${c.crew_id || "Crew"} · ${c.ticket_key}`).join(", ")}`
      );
    } else if (activeCount > 0) {
      successTipParts.push(`${activeCount} active workload${activeCount === 1 ? "" : "s"}`);
    }

    const kpiStrip = el("div", "kpi-strip");
    const kpis = [
      {
        label: "Total Runs",
        value: String(agent.total_runs),
        sub: "Recorded telemetry runs",
        tooltip: totalRunsTipParts.join("\n") || `${agent.total_runs} recorded telemetry runs`,
      },
      {
        label: "OK / Pass",
        value: String(okPassTotal),
        sub: `OK: ${agent.ok_count} · Pass: ${agent.pass_count}`,
        tooltip: okPassTipParts.join("\n"),
      },
      {
        label: "Fail",
        value: String(agent.fail_count),
        sub: "Failed / error runs",
        tooltip: failTipParts.join("\n") || `${agent.fail_count} failed / error runs`,
      },
      {
        label: "Success Rate",
        value:
          agent.success_rate_percent !== null ? formatPercent(agent.success_rate_percent) : "N/A",
        sub: successRateSub,
        tooltip: successTipParts.join("\n"),
      },
    ];

    for (const kpi of kpis) {
      const card = el("div", "kpi-card");
      card.tabIndex = 0;
      if (kpi.tooltip && typeof setCustomTooltip === "function") {
        setCustomTooltip(card, kpi.tooltip, `${kpi.label}: ${kpi.value}`);
      }
      card.appendChild(el("span", "kpi-label", kpi.label));
      card.appendChild(el("span", "kpi-value mono", kpi.value));
      card.appendChild(el("span", "kpi-sub", kpi.sub));
      kpiStrip.appendChild(card);
    }
    summaryBody.appendChild(kpiStrip);

    if (activeCrews.length > 0 && typeof buildAgentRunningStrip === "function") {
      summaryBody.appendChild(buildAgentRunningStrip(agent, activeCrews));
    }

    const latestBox = el("div", `agent-latest-box${isReportView ? "" : " hidden"}`);
    latestBox.hidden = !isReportView;
    const latestHeader = el("div", "agent-latest-header");
    latestHeader.appendChild(el("span", "agent-latest-title", "Latest Activity"));

    if (resolvedLatestRun) {
      const latestCrewLabel =
        typeof resolvedLatestRun.crew === "string" ? resolvedLatestRun.crew.trim() : "";
      const latestMetaText = [
        formatTimestamp(resolvedLatestRun.ts),
        resolvedLatestRun.project,
        latestCrewLabel,
        String(resolvedLatestRun.status || "").toUpperCase(),
      ]
        .filter(Boolean)
        .join(" · ");
      latestHeader.appendChild(el("span", "panel-meta mono", latestMetaText));
      latestBox.appendChild(latestHeader);
      latestBox.appendChild(
        createClampableNote({
          text: resolvedLatestRun.notes,
          fallback: "No notes recorded for this run.",
          clampLines: NOTE_CLAMP_1_LINES,
          maxChars: NOTE_CLAMP_1_CHARS,
          key: buildRunNoteKey(`agent-latest:${agent.role}`, resolvedLatestRun, 0),
          textClass: "agent-latest-notes note-text",
          noteIdPrefix: `ag-latest-${agent.role}`,
          project: resolvedLatestRun.project || "",
        })
      );
    } else {
      latestBox.appendChild(latestHeader);
      latestBox.appendChild(
        el(
          "p",
          "agent-latest-notes note-text is-fallback",
          `No ${agent.label} runs recorded in runs.jsonl yet.`
        )
      );
    }
    summaryBody.appendChild(latestBox);
    if (typeof document.createDocumentFragment === "function") {
      const summaryFrag = document.createDocumentFragment();
      summaryFrag.appendChild(summaryHeader);
      summaryFrag.appendChild(summaryBody);
      swapChildren(summaryPanel, summaryFrag);
    } else {
      swapChildren(summaryPanel, summaryHeader, summaryBody);
    }

    // Inline segmented view switcher: primary document first, Run History on demand
    let subviewBar;
    let reportViewBtn;
    let historyViewBtn;
    let artifactPanel;
    let artifactHeader;
    let artifactBody;
    let activityPanel;
    let activityHeader;
    let activityBody;
    let workloadsSub;
    let workloadsSubMeta;
    let agentFreezeBtn;
    let agentClearBtn;
    let agentWlList;
    let historySub;
    let scaffold;

    if (hasLiveScaffold) {
      scaffold = container._agentScaffold;
      subviewBar = existingSubviewBar;
      reportViewBtn = scaffold.reportViewBtn;
      historyViewBtn = scaffold.historyViewBtn;
      artifactPanel = existingArtifactPanel;
      artifactHeader = existingArtifactHeader || el("div", "panel-header");
      artifactBody = existingArtifactBody || el("div", "panel-body");
      activityPanel = existingActivityPanel;
      activityHeader = scaffold.activityHeader;
      activityBody = scaffold.activityBody;
      workloadsSub = scaffold.workloadsSub;
      workloadsSubMeta = scaffold.workloadsSubMeta;
      agentFreezeBtn = scaffold.agentFreezeBtn;
      agentClearBtn = scaffold.agentClearBtn;
      agentWlList = scaffold.agentWlList;
      historySub = scaffold.historySub;

      scaffold.latestBox = latestBox;
      reportViewBtn.textContent = reportLabel;
      reportViewBtn.classList.toggle("is-active", isReportView);
      reportViewBtn.setAttribute("aria-selected", String(isReportView));
      reportViewBtn.tabIndex = isReportView ? 0 : -1;

      historyViewBtn.textContent = `Run History (${runCount})`;
      historyViewBtn.classList.toggle("is-active", !isReportView);
      historyViewBtn.setAttribute("aria-selected", String(!isReportView));
      historyViewBtn.tabIndex = !isReportView ? 0 : -1;

      artifactPanel.className = `panel agent-artifact-panel${isReportView ? "" : " hidden"}`;
      artifactPanel.hidden = !isReportView;
      activityPanel.className = `panel agent-activity-panel${!isReportView ? "" : " hidden"}`;
      activityPanel.hidden = isReportView;
      if (
        agent.role === "ui-designer" &&
        subviewBar &&
        typeof syncUiDesignerStudioLauncher === "function"
      ) {
        syncUiDesignerStudioLauncher(subviewBar);
      }
    } else {
      subviewBar = el("div", "agent-subview-bar");
      const viewSwitcher = el("div", "agent-view-switcher");
      viewSwitcher.setAttribute("role", "tablist");
      viewSwitcher.setAttribute("aria-label", `${agent.label} agent views`);

      reportViewBtn = el(
        "button",
        `agent-view-switch-btn${isReportView ? " is-active" : ""}`,
        reportLabel
      );
      reportViewBtn.type = "button";
      reportViewBtn.id = reportTabId;
      reportViewBtn.setAttribute("role", "tab");
      reportViewBtn.setAttribute("data-agent-view", "report");
      reportViewBtn.setAttribute("aria-selected", String(isReportView));
      reportViewBtn.setAttribute("aria-controls", reportPanelId);
      reportViewBtn.tabIndex = isReportView ? 0 : -1;

      historyViewBtn = el(
        "button",
        `agent-view-switch-btn${!isReportView ? " is-active" : ""}`,
        `Run History (${runCount})`
      );
      historyViewBtn.type = "button";
      historyViewBtn.id = historyTabId;
      historyViewBtn.setAttribute("role", "tab");
      historyViewBtn.setAttribute("data-agent-view", "history");
      historyViewBtn.setAttribute("aria-selected", String(!isReportView));
      historyViewBtn.setAttribute("aria-controls", historyPanelId);
      historyViewBtn.tabIndex = !isReportView ? 0 : -1;

      viewSwitcher.appendChild(reportViewBtn);
      viewSwitcher.appendChild(historyViewBtn);
      subviewBar.appendChild(viewSwitcher);
      if (agent.role === "ui-designer" && typeof syncUiDesignerStudioLauncher === "function") {
        syncUiDesignerStudioLauncher(subviewBar);
      }

      // Primary View (Default): Full-Width .agent-board Document Preview
      artifactPanel = el(
        "section",
        `panel agent-artifact-panel${isReportView ? "" : " hidden"}`
      );
      artifactPanel.id = reportPanelId;
      artifactPanel.setAttribute("role", "tabpanel");
      artifactPanel.setAttribute("aria-labelledby", reportTabId);
      artifactPanel.hidden = !isReportView;
      artifactHeader = el("div", "panel-header");
      artifactBody = el("div", "panel-body");
      artifactPanel.appendChild(artifactHeader);
      artifactPanel.appendChild(artifactBody);

      // Secondary View (On-Demand): Full-Width Live Workloads & Run History
      activityPanel = el(
        "section",
        `panel agent-activity-panel${!isReportView ? "" : " hidden"}`
      );
      activityPanel.id = historyPanelId;
      activityPanel.setAttribute("role", "tabpanel");
      activityPanel.setAttribute("aria-labelledby", historyTabId);
      activityPanel.hidden = isReportView;

      activityHeader = el("div", "panel-header");
      activityBody = el("div", "panel-body agent-section-stack");

      // Persistent Live Workloads subsection (stays mounted across polls so Freeze preserves DOM/focus/selection)
      workloadsSub = el("div", "agent-subsection agent-workloads-subsection");
      const workloadsSubHeader = el("div", "agent-subsection-header agent-workloads-header");
      const workloadsSubHeaderLeft = el("div", "agent-workloads-header-left");
      workloadsSubHeaderLeft.appendChild(el("h4", "agent-subsection-title", "Live Workloads"));
      workloadsSubMeta = el("span", "panel-meta mono", "");
      workloadsSubHeaderLeft.appendChild(workloadsSubMeta);
      workloadsSubHeader.appendChild(workloadsSubHeaderLeft);

      const agentWlControls = el("div", "workload-controls");
      agentWlControls.setAttribute("role", "group");
      agentWlControls.setAttribute(
        "aria-label",
        `${agent.label || agent.role} workload viewport controls`
      );

      agentFreezeBtn = el("button", "workload-ctrl-btn workload-freeze-btn", "Freeze");
      agentFreezeBtn.type = "button";
      agentFreezeBtn.setAttribute("aria-pressed", "false");
      agentFreezeBtn.setAttribute("data-workload-scope", agent.role);
      agentFreezeBtn.addEventListener("click", () => {
        if (typeof toggleWorkloadFreeze === "function") {
          toggleWorkloadFreeze(agent.role);
        }
      });

      agentClearBtn = el("button", "workload-ctrl-btn workload-clear-btn", "Clear recent");
      agentClearBtn.type = "button";
      agentClearBtn.disabled = true;
      agentClearBtn.setAttribute("aria-disabled", "true");
      agentClearBtn.setAttribute("data-workload-scope", agent.role);
      agentClearBtn.addEventListener("click", () => {
        if (typeof clearRecentWorkloads === "function") {
          clearRecentWorkloads(agent.role);
        }
      });

      agentWlControls.appendChild(agentFreezeBtn);
      agentWlControls.appendChild(agentClearBtn);
      workloadsSubHeader.appendChild(agentWlControls);
      workloadsSub.appendChild(workloadsSubHeader);

      agentWlList = el("div", "workloads-list agent-workloads-list");
      agentWlList.setAttribute("role", "region");
      agentWlList.setAttribute("aria-label", `${agent.label || agent.role} live and recent workloads`);
      agentWlList.setAttribute("data-workload-scope", agent.role);
      agentWlList.addEventListener("scroll", () => {
        if (
          state.workloadScrollTop &&
          typeof agentWlList.scrollTop === "number" &&
          Number.isFinite(agentWlList.scrollTop) &&
          (isWorkloadScopeVisible(agent.role) || agentWlList.scrollTop > 0)
        ) {
          state.workloadScrollTop[agent.role] = agentWlList.scrollTop;
        }
      });
      workloadsSub.appendChild(agentWlList);

      historySub = el("div", "agent-subsection");
      activityBody.appendChild(workloadsSub);
      activityBody.appendChild(historySub);
      activityPanel.appendChild(activityHeader);
      activityPanel.appendChild(activityBody);

      scaffold = {
        latestBox,
        reportViewBtn,
        historyViewBtn,
        artifactPanel,
        artifactHeader,
        artifactBody,
        activityPanel,
        activityHeader,
        activityBody,
        workloadsSub,
        workloadsSubMeta,
        agentFreezeBtn,
        agentClearBtn,
        agentWlList,
        historySub,
        workloadsInitialized: false,
        latestArtifact: null,
        artifactsCount: 0,
      };
      container._agentScaffold = scaffold;

      const applyAgentView = (nextView, viewOptions = {}) => {
        const resolvedView = nextView === "history" ? "history" : "report";
        if (state.agentActiveView) {
          state.agentActiveView[agent.role] = resolvedView;
        }
        const showReport = resolvedView === "report";

        scaffold.reportViewBtn.classList.toggle("is-active", showReport);
        scaffold.reportViewBtn.setAttribute("aria-selected", String(showReport));
        scaffold.reportViewBtn.tabIndex = showReport ? 0 : -1;

        scaffold.historyViewBtn.classList.toggle("is-active", !showReport);
        scaffold.historyViewBtn.setAttribute("aria-selected", String(!showReport));
        scaffold.historyViewBtn.tabIndex = !showReport ? 0 : -1;

        if (scaffold.latestBox) {
          scaffold.latestBox.classList.toggle("hidden", !showReport);
          scaffold.latestBox.hidden = !showReport;
        }

        scaffold.artifactPanel.classList.toggle("hidden", !showReport);
        scaffold.artifactPanel.hidden = !showReport;

        if (
          showReport &&
          !scaffold.activityPanel.hidden &&
          scaffold.agentWlList &&
          state.workloadScrollTop &&
          typeof scaffold.agentWlList.scrollTop === "number" &&
          Number.isFinite(scaffold.agentWlList.scrollTop) &&
          scaffold.agentWlList.scrollTop > 0
        ) {
          state.workloadScrollTop[agent.role] = scaffold.agentWlList.scrollTop;
        }
        scaffold.activityPanel.classList.toggle("hidden", showReport);
        scaffold.activityPanel.hidden = showReport;
        if (!showReport) {
          if (typeof updateMountedAgentWorkloadViewport === "function") {
            updateMountedAgentWorkloadViewport(agent.role);
          }
          const mountedWlList =
            typeof scaffold.activityPanel.querySelector === "function"
              ? scaffold.activityPanel.querySelector(".agent-workloads-list")
              : null;
          if (mountedWlList && state.workloadScrollTop && state.workloadScrollTop[agent.role] > 0) {
            mountedWlList.scrollTop = state.workloadScrollTop[agent.role];
          }
        }
        if (typeof syncWorkloadAgeTicker === "function") {
          syncWorkloadAgeTicker();
        }

        if (viewOptions.focusTab) {
          const targetBtn = showReport ? scaffold.reportViewBtn : scaffold.historyViewBtn;
          if (typeof targetBtn.focus === "function") {
            targetBtn.focus();
          }
        }
      };

      reportViewBtn.addEventListener("click", () => {
        applyAgentView("report");
      });
      historyViewBtn.addEventListener("click", () => {
        applyAgentView("history");
      });

      const switchButtons = [
        { btn: reportViewBtn, view: "report" },
        { btn: historyViewBtn, view: "history" },
      ];
      switchButtons.forEach((entry, idx) => {
        entry.btn.addEventListener("keydown", (event) => {
          if (!event) {
            return;
          }
          let nextIdx = null;
          if (event.key === "ArrowRight") {
            nextIdx = (idx + 1) % switchButtons.length;
          } else if (event.key === "ArrowLeft") {
            nextIdx = (idx - 1 + switchButtons.length) % switchButtons.length;
          } else if (event.key === "Home") {
            nextIdx = 0;
          } else if (event.key === "End") {
            nextIdx = switchButtons.length - 1;
          }
          if (nextIdx !== null) {
            if (typeof event.preventDefault === "function") {
              event.preventDefault();
            }
            applyAgentView(switchButtons[nextIdx].view, { focusTab: true });
          }
        });
      });
    }

    const artifacts = agent.artifacts || [];
    let activeArtifact = null;
    if (artifacts.length > 0) {
      const preferredProject = state.selectedArtifactProject[agent.role];
      activeArtifact =
        artifacts.find((item) => item.project === preferredProject) || artifacts[0];
      state.selectedArtifactProject[agent.role] = activeArtifact.project;
    }

    const currentPreviewMode = getArtifactPreviewMode(agent.role);
    scaffold.latestArtifact = activeArtifact;
    scaffold.artifactsCount = artifacts.length;

    const nextHeaderFingerprint = [
      agent.artifact_filename || "",
      String(artifacts.length),
      activeArtifact ? activeArtifact.project || "" : "",
      activeArtifact && activeArtifact.error ? "err" : activeArtifact ? "ok" : "none",
      currentPreviewMode,
    ].join("|");
    const prevHeaderFingerprint =
      hasLiveScaffold && typeof artifactHeader.getAttribute === "function"
        ? artifactHeader.getAttribute("data-header-fingerprint")
        : null;

    if (!hasLiveScaffold || prevHeaderFingerprint !== nextHeaderFingerprint) {
      const artifactTitleWrap = el("div", "panel-title-wrap");
      artifactTitleWrap.appendChild(el("h3", "panel-title", `${agent.artifact_filename} Preview`));
      artifactTitleWrap.appendChild(
        el(
          "span",
          "panel-meta mono",
          `${artifacts.length} project${artifacts.length === 1 ? "" : "s"}`
        )
      );

      const artifactHeaderActions = el("div", "artifact-header-actions");
      let renderedModeBtn = null;
      let rawModeBtn = null;

      if (activeArtifact && !activeArtifact.error) {
        const modeToggle = el("div", "artifact-mode-toggle");
        modeToggle.setAttribute("role", "group");
        modeToggle.setAttribute("aria-label", `${agent.artifact_filename} preview display mode`);

        renderedModeBtn = el(
          "button",
          `artifact-mode-btn${currentPreviewMode === "rendered" ? " is-active" : ""}`,
          "Rendered"
        );
        renderedModeBtn.type = "button";
        renderedModeBtn.setAttribute("data-preview-mode", "rendered");
        renderedModeBtn.setAttribute("aria-pressed", String(currentPreviewMode === "rendered"));

        rawModeBtn = el(
          "button",
          `artifact-mode-btn${currentPreviewMode === "raw" ? " is-active" : ""}`,
          "Raw"
        );
        rawModeBtn.type = "button";
        rawModeBtn.setAttribute("data-preview-mode", "raw");
        rawModeBtn.setAttribute("aria-pressed", String(currentPreviewMode === "raw"));

        modeToggle.appendChild(renderedModeBtn);
        modeToggle.appendChild(rawModeBtn);

        const reportTextSizeBtn = el(
          "button",
          `btn-ghost text-size-btn js-text-size-toggle${state.textSize === "large" ? " is-active" : ""}`,
          state.textSize === "large" ? "A−" : "A+"
        );
        reportTextSizeBtn.type = "button";
        reportTextSizeBtn.setAttribute("aria-pressed", String(state.textSize === "large"));
        reportTextSizeBtn.setAttribute(
          "aria-label",
          state.textSize === "large"
            ? "Use standard reading text size"
            : "Use larger reading text size"
        );
        reportTextSizeBtn.setAttribute(
          "data-tooltip",
          state.textSize === "large"
            ? "Switch back to standard reading size"
            : "Enlarge reading text"
        );
        reportTextSizeBtn.addEventListener("click", () => {
          if (typeof toggleHqTextSize === "function") {
            toggleHqTextSize();
          }
        });
        artifactHeaderActions.appendChild(reportTextSizeBtn);
        artifactHeaderActions.appendChild(modeToggle);

        const applyPreviewMode = (nextMode) => {
          const resolvedMode = nextMode === "raw" ? "raw" : "rendered";
          state.artifactPreviewMode[agent.role] = resolvedMode;
          const isRendered = resolvedMode === "rendered";
          if (renderedModeBtn) {
            renderedModeBtn.classList.toggle("is-active", isRendered);
            renderedModeBtn.setAttribute("aria-pressed", String(isRendered));
          }
          if (rawModeBtn) {
            rawModeBtn.classList.toggle("is-active", !isRendered);
            rawModeBtn.setAttribute("aria-pressed", String(!isRendered));
          }
          const latestArtifact = scaffold.latestArtifact || activeArtifact;
          let previewNode = findDirectChildByClass(artifactBody, "artifact-preview");
          if (previewNode && previewNode.getAttribute("data-preview-mode") !== resolvedMode) {
            const nextPreview = createArtifactPreviewElement(latestArtifact, resolvedMode);
            const nextFp = computePreviewFp(latestArtifact, resolvedMode);
            if (typeof nextPreview.setAttribute === "function") {
              nextPreview.setAttribute("data-preview-fingerprint", nextFp);
            }
            previewNode.replaceWith(nextPreview);
            previewNode = nextPreview;
            if (typeof artifactHeader.setAttribute === "function") {
              artifactHeader.setAttribute(
                "data-header-fingerprint",
                [
                  agent.artifact_filename || "",
                  String(scaffold.artifactsCount),
                  latestArtifact ? latestArtifact.project || "" : "",
                  "ok",
                  resolvedMode,
                ].join("|")
              );
            }
          }
        };

        if (renderedModeBtn) {
          renderedModeBtn.addEventListener("click", () => {
            applyPreviewMode("rendered");
          });
        }
        if (rawModeBtn) {
          rawModeBtn.addEventListener("click", () => {
            applyPreviewMode("raw");
          });
        }
      }

      if (typeof document.createDocumentFragment === "function") {
        const hdrFrag = document.createDocumentFragment();
        hdrFrag.appendChild(artifactTitleWrap);
        if (artifactHeaderActions.childNodes.length > 0) {
          hdrFrag.appendChild(artifactHeaderActions);
        }
        swapChildren(artifactHeader, hdrFrag);
      } else if (artifactHeaderActions.childNodes.length > 0) {
        swapChildren(artifactHeader, artifactTitleWrap, artifactHeaderActions);
      } else {
        swapChildren(artifactHeader, artifactTitleWrap);
      }
      if (typeof artifactHeader.setAttribute === "function") {
        artifactHeader.setAttribute("data-header-fingerprint", nextHeaderFingerprint);
      }
    }

    const buildArtifactChromeNodes = () => {
      const nodes = [];
      let projectTabs = null;
      if (artifacts.length > 1) {
        projectTabs = el("div", "artifact-project-tabs");
        projectTabs.setAttribute("role", "group");
        projectTabs.setAttribute("aria-label", `Select project for ${agent.artifact_filename}`);
        for (const item of artifacts) {
          const btn = el(
            "button",
            `artifact-project-btn${item.project === activeArtifact.project ? " is-active" : ""}`,
            item.project
          );
          btn.type = "button";
          btn.setAttribute("aria-pressed", String(item.project === activeArtifact.project));
          btn.addEventListener("click", () => {
            const prevProj = state.selectedArtifactProject[agent.role];
            state.selectedArtifactProject[agent.role] = item.project;
            const latestAgent =
              (state.latestAgentByRole && state.latestAgentByRole[agent.role]) || agent;
            renderAgentView(latestAgent, { resetPreviewScroll: prevProj !== item.project });
          });
          projectTabs.appendChild(btn);
        }
      }

      const metaBar = el("div", "artifact-meta-bar");
      const metaLeft = el("div", "workspace-badges");
      const pathLabel =
        artifacts.length === 1
          ? `${activeArtifact.project} · ${activeArtifact.relative_path}`
          : activeArtifact.relative_path;
      metaLeft.appendChild(el("span", "mono", pathLabel));
      if (activeArtifact.truncated) {
        metaLeft.appendChild(el("span", "badge badge-warn", "Truncated preview"));
      }
      metaBar.appendChild(metaLeft);

      const metaDetails = [];
      if (activeArtifact.updated_at) {
        metaDetails.push(`Updated ${formatTimestamp(activeArtifact.updated_at)}`);
      }
      if (!activeArtifact.error) {
        metaDetails.push(
          `${activeArtifact.line_count} lines · ${formatBytes(activeArtifact.size_bytes)}`
        );
      }
      metaBar.appendChild(el("span", "mono", metaDetails.join(" · ")));
      if (projectTabs) {
        const toolbarRow = el("div", "artifact-toolbar-row");
        toolbarRow.appendChild(projectTabs);
        toolbarRow.appendChild(metaBar);
        nodes.push(toolbarRow);
      } else {
        nodes.push(metaBar);
      }

      const relatedFiles = Array.isArray(activeArtifact.related_files)
        ? activeArtifact.related_files
        : [];
      if (relatedFiles.length > 0) {
        const screenshotsRow = el("div", "board-files-row artifact-screenshots-row");
        const expandKey = `${agent.role}:${activeArtifact.project}`;
        const details = el("details", "board-files-disclosure artifact-screenshots-disclosure");
        if (state.artifactScreenshotsExpanded[expandKey]) {
          details.open = true;
        }
        details.addEventListener("toggle", () => {
          state.artifactScreenshotsExpanded[expandKey] = details.open;
        });

        const summary = el("summary", "board-files-summary artifact-screenshots-summary");
        summary.appendChild(el("span", "board-label", "Screenshots"));
        summary.appendChild(document.createTextNode(" "));
        const countText =
          relatedFiles.length === 1 ? "(1 file)" : `(${relatedFiles.length} files)`;
        summary.appendChild(el("span", "artifact-screenshots-count mono", countText));
        details.appendChild(summary);

        const filesList = el("ul", "board-files-list artifact-screenshots-list mono");
        const projectName = String(activeArtifact.project || "").trim();
        const galleryItems = relatedFiles.map((filePath) => {
          const rawPath = String(filePath);
          const relName = rawPath.replace(/^screenshots\//, "");
          const encodedRel = relName
            .split("/")
            .filter(Boolean)
            .map((seg) => encodeURIComponent(seg))
            .join("/");
          const isImage = Boolean(projectName && encodedRel && /\.(png|jpe?g|webp|gif)$/i.test(relName));
          const url = isImage
            ? `/api/projects/${encodeURIComponent(projectName)}/screenshots/${encodedRel}`
            : "";
          return {
            filePath: rawPath,
            label: relName || rawPath,
            url,
          };
        });

        const imageItems = galleryItems.filter((item) => Boolean(item.url));

        galleryItems.forEach((item) => {
          const li = el("li", "", item.filePath);
          if (item.url) {
            const imgIdx = imageItems.indexOf(item);
            if (li.classList && typeof li.classList.add === "function") {
              li.classList.add("is-clickable");
            }
            if (typeof li.setAttribute === "function") {
              li.setAttribute("role", "button");
              li.setAttribute("tabindex", "0");
            }
            if (typeof li.addEventListener === "function") {
              li.addEventListener("click", () => {
                openBoardScreenshotLightbox(projectName, imageItems, imgIdx >= 0 ? imgIdx : 0, li);
              });
            }
          }
          filesList.appendChild(li);
        });
        details.appendChild(filesList);

        screenshotsRow.appendChild(details);
        if (imageItems.length > 0) {
          const galleryBtn = el(
            "button",
            "artifact-screenshots-gallery-btn",
            `View Gallery (${imageItems.length})`
          );
          galleryBtn.type = "button";
          galleryBtn.addEventListener("click", () => {
            openBoardScreenshotLightbox(projectName, imageItems, 0, galleryBtn);
          });
          screenshotsRow.appendChild(galleryBtn);
        }
        nodes.push(screenshotsRow);
      }
      return nodes;
    };

    let activePreviewNode = null;
    let previewWasReusedInPlace = false;

    if (artifacts.length === 0) {
      const prevBodyFp =
        hasLiveScaffold && typeof artifactBody.getAttribute === "function"
          ? artifactBody.getAttribute("data-preview-fingerprint")
          : null;
      const emptyFp = `empty|${agent.artifact_filename || ""}`;
      if (!hasLiveScaffold || prevBodyFp !== emptyFp) {
        const emptyDoc = el("div", "empty-state");
        emptyDoc.appendChild(el("span", "badge badge-neutral", "No Document"));
        emptyDoc.appendChild(
          el(
            "span",
            "empty-state-title",
            `No workspace project currently has .agent-board/${agent.artifact_filename}`
          )
        );
        swapChildren(artifactBody, emptyDoc);
        if (typeof artifactBody.setAttribute === "function") {
          artifactBody.setAttribute("data-preview-fingerprint", emptyFp);
          artifactBody.setAttribute("data-chrome-fingerprint", "");
        }
      }
    } else {
      const relatedFiles = Array.isArray(activeArtifact.related_files)
        ? activeArtifact.related_files
        : [];
      const nextPreviewFingerprint = computePreviewFp(activeArtifact, currentPreviewMode);
      const nextChromeFingerprint = JSON.stringify([
        artifacts.map((a) => a.project || ""),
        activeArtifact.project || "",
        activeArtifact.relative_path || "",
        Boolean(activeArtifact.truncated),
        activeArtifact.updated_at || "",
        activeArtifact.line_count ?? null,
        activeArtifact.size_bytes ?? null,
        relatedFiles,
        Boolean(state.artifactScreenshotsExpanded[`${agent.role}:${activeArtifact.project}`]),
      ]);

      const livePreview = hasLiveScaffold
        ? findDirectChildByClass(artifactBody, "artifact-preview")
        : null;
      const livePreviewFp =
        livePreview && typeof livePreview.getAttribute === "function"
          ? livePreview.getAttribute("data-preview-fingerprint")
          : null;

      if (
        hasLiveScaffold &&
        !activeArtifact.error &&
        livePreview &&
        livePreviewFp === nextPreviewFingerprint
      ) {
        // Keep the live .artifact-preview DOM node strictly mounted in place.
        activePreviewNode = livePreview;
        previewWasReusedInPlace = true;
        const prevChromeFp =
          typeof artifactBody.getAttribute === "function"
            ? artifactBody.getAttribute("data-chrome-fingerprint")
            : null;
        if (
          prevChromeFp !== nextChromeFingerprint &&
          typeof artifactBody.insertBefore === "function" &&
          typeof artifactBody.removeChild === "function"
        ) {
          while (artifactBody.firstChild && artifactBody.firstChild !== livePreview) {
            artifactBody.removeChild(artifactBody.firstChild);
          }
          const chromeNodes = buildArtifactChromeNodes();
          if (typeof document.createDocumentFragment === "function") {
            const chromeFrag = document.createDocumentFragment();
            for (const node of chromeNodes) {
              chromeFrag.appendChild(node);
            }
            artifactBody.insertBefore(chromeFrag, livePreview);
          } else {
            for (const node of chromeNodes) {
              artifactBody.insertBefore(node, livePreview);
            }
          }
          if (typeof artifactBody.setAttribute === "function") {
            artifactBody.setAttribute("data-chrome-fingerprint", nextChromeFingerprint);
          }
        }
        if (resetPreviewScroll) {
          activePreviewNode.scrollTop = 0;
          activePreviewNode.scrollLeft = 0;
        }
      } else {
        const chromeNodes = buildArtifactChromeNodes();
        const bodyNodes = [...chromeNodes];
        if (activeArtifact.error) {
          bodyNodes.push(el("div", "alert-banner alert-danger", activeArtifact.error));
        } else {
          const previewNode = createArtifactPreviewElement(activeArtifact, currentPreviewMode);
          if (typeof previewNode.setAttribute === "function") {
            previewNode.setAttribute("data-preview-fingerprint", nextPreviewFingerprint);
          }
          activePreviewNode = previewNode;
          bodyNodes.push(previewNode);
        }
        if (typeof document.createDocumentFragment === "function") {
          const bodyFrag = document.createDocumentFragment();
          for (const node of bodyNodes) {
            bodyFrag.appendChild(node);
          }
          swapChildren(artifactBody, bodyFrag);
        } else {
          swapChildren(artifactBody, ...bodyNodes);
        }
        if (typeof artifactBody.setAttribute === "function") {
          artifactBody.setAttribute("data-preview-fingerprint", nextPreviewFingerprint);
          artifactBody.setAttribute("data-chrome-fingerprint", nextChromeFingerprint);
        }
      }
    }

    // Secondary View (On-Demand): Full-Width Live Workloads & Run History
    const activityTitleWrap = el("div", "panel-title-wrap");
    activityTitleWrap.appendChild(el("h3", "panel-title", "Process & Run History"));
    activityTitleWrap.appendChild(
      el("span", "panel-meta mono", `${historyRuns.length} of ${runCount} runs`)
    );
    let activityStatusNode;
    if (agent.is_running && activeCount > 0) {
      activityStatusNode = el("span", "badge badge-info", `${activeCount} Active`);
    } else if (agent.is_running && activeCrews.length >= 2) {
      activityStatusNode = el("span", "panel-meta mono", `${activeCrews.length} active crews`);
    } else if (agent.is_running) {
      activityStatusNode = el(
        "span",
        "panel-meta mono",
        agent.active_stage ? `Active · ${agent.active_stage}` : "Active"
      );
    } else {
      activityStatusNode = el("span", "panel-meta mono", "Idle");
    }
    if (typeof document.createDocumentFragment === "function") {
      const activityHeaderFrag = document.createDocumentFragment();
      activityHeaderFrag.appendChild(activityTitleWrap);
      activityHeaderFrag.appendChild(activityStatusNode);
      swapChildren(activityHeader, activityHeaderFrag);
    } else {
      swapChildren(activityHeader, activityTitleWrap, activityStatusNode);
    }

    // Live Workloads subsection (in-place update; frozen scope preserves DOM, focus & selection)
    const expectedText =
      agent.workload_categories && agent.workload_categories.length > 0
        ? `Monitors: ${agent.workload_categories.join(", ")}`
        : agent.role === "ui-designer"
          ? "Design role"
          : agent.role === "boss"
            ? "Orchestrator role"
            : `${agent.label || "Agent"} role`;
    if (workloadsSubMeta && workloadsSubMeta.textContent !== expectedText) {
      workloadsSubMeta.textContent = expectedText;
    }

    const artifactRef = agent.artifact_filename || "artifact";
    let idleMsg;
    if (agent.is_running && activeCrews.length >= 2) {
      const multiCtx = activeCrews
        .map((crew) =>
          [
            crew.crew_id && String(crew.crew_id).trim(),
            String(crew.ticket_key).trim(),
            crew.stage && String(crew.stage).trim(),
          ]
            .filter(Boolean)
            .join(" · ")
        )
        .filter(Boolean)
        .join(" | ");
      idleMsg = `Active in ${activeCrews.length} crews (${multiCtx}) — no child workloads running`;
    } else {
      const soleCrew = activeCrews.length === 1 ? activeCrews[0] : null;
      const activeCtx = soleCrew
        ? [
            soleCrew.crew_id && String(soleCrew.crew_id).trim(),
            String(soleCrew.ticket_key).trim(),
            soleCrew.stage || agent.active_stage,
          ]
            .filter(Boolean)
            .join(" · ")
        : [agent.active_ticket_key, agent.active_stage].filter(Boolean).join(" · ");
      idleMsg =
        agent.is_running && activeCtx
          ? `Active in crew (${activeCtx}) — no child workloads running`
          : agent.workload_categories && agent.workload_categories.length > 0
            ? `Idle — no active ${agent.workload_categories.join(" / ")} workloads`
            : agent.role === "ui-designer"
              ? `Idle — design runs tracked via telemetry and ${artifactRef}`
              : agent.role === "boss"
                ? `Idle — orchestration runs tracked via telemetry and ${artifactRef}`
                : `Idle — runs tracked via telemetry and ${artifactRef}`;
    }

    const nextWorkloadsListNode = agentWlList;
    agentWlList.setAttribute("data-idle-message", idleMsg);
    const isAgentWorkloadsFrozen = Boolean(
      state.workloadFrozen && state.workloadFrozen[agent.role]
    );
    const preserveFrozenWorkloadsDom = Boolean(
      isAgentWorkloadsFrozen && scaffold && scaffold.workloadsInitialized
    );

    if (
      typeof syncWorkloadBuffer === "function" &&
      typeof getDisplayedWorkloadSnapshot === "function" &&
      typeof renderWorkloadEntriesIntoViewport === "function" &&
      typeof syncWorkloadControlButtons === "function"
    ) {
      const nowMs = Date.now();
      syncWorkloadBuffer(agent.role, activeWorkloads, nowMs);
      const wlSnap = getDisplayedWorkloadSnapshot(agent.role, nowMs);
      if (!preserveFrozenWorkloadsDom) {
        renderWorkloadEntriesIntoViewport(agentWlList, wlSnap.entries, {
          scope: agent.role,
          isFrozen: wlSnap.isFrozen,
          nowMs: wlSnap.nowMs,
          idleMessage: idleMsg,
        });
      }
      syncWorkloadControlButtons(
        agentFreezeBtn,
        agentClearBtn,
        agentWlList,
        wlSnap.isFrozen,
        typeof hasExitedWorkloadEntries === "function"
          ? hasExitedWorkloadEntries(wlSnap.entries)
          : false
      );
      if (scaffold) {
        scaffold.workloadsInitialized = true;
      }
      if (typeof syncWorkloadAgeTicker === "function") {
        syncWorkloadAgeTicker();
      }
    } else if (!preserveFrozenWorkloadsDom) {
      if (activeWorkloads.length === 0) {
        swapChildren(agentWlList, el("div", "workload-idle-strip", idleMsg));
      } else {
        const wlNodes = activeWorkloads.map((item) =>
          item.kind === "process"
            ? createWorkloadProcessItem(item.data)
            : createWorkloadContainerItem(item.data)
        );
        swapChildren(agentWlList, ...wlNodes);
      }
      if (scaffold) {
        scaffold.workloadsInitialized = true;
      }
    }

    // Run History subsection (updated in place without detaching workloadsSub)
    const runsExpanded = Boolean(state.agentRunsExpanded[agent.role]);
    const visibleHistoryRuns = runsExpanded
      ? historyRuns
      : historyRuns.slice(0, DEFAULT_AGENT_RUNS_LIMIT);

    const historySubHeader = el("div", "agent-subsection-header");
    historySubHeader.appendChild(el("h4", "agent-subsection-title", "Run History"));
    historySubHeader.appendChild(
      el(
        "span",
        "panel-meta mono",
        `Showing ${visibleHistoryRuns.length} of ${historyRuns.length} runs · role=${agent.role}`
      )
    );

    const tableScroll = el("div", "table-scroll");
    const table = el("table", "data-table");
    table.setAttribute("aria-label", `${agent.label} run history`);

    const thead = el("thead");
    const headRow = el("tr");
    for (const heading of ["Timestamp", "Project", "Status", "Notes"]) {
      const th = el("th", "", heading);
      th.scope = "col";
      headRow.appendChild(th);
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el("tbody");
    if (historyRuns.length === 0) {
      const emptyRow = el("tr");
      const emptyCell = el("td", "table-empty", `No ${agent.label} runs recorded yet.`);
      emptyCell.colSpan = 4;
      emptyRow.appendChild(emptyCell);
      tbody.appendChild(emptyRow);
    } else {
      const seenSignatures = new Map();
      for (let rowIdx = 0; rowIdx < visibleHistoryRuns.length; rowIdx += 1) {
        const run = visibleHistoryRuns[rowIdx];
        const isLatestRow = rowIdx === 0;
        const row = el("tr", isLatestRow ? "run-row-latest" : "");
        if (isLatestRow) {
          row.setAttribute("data-latest-run", "true");
        }
        if (isLatestRow) {
          const tsCell = el("td", "cell-ts mono");
          tsCell.appendChild(document.createTextNode(formatTimestamp(run.ts)));
          tsCell.appendChild(el("span", "run-latest-tag mono", "Latest"));
          row.appendChild(tsCell);
        } else {
          row.appendChild(el("td", "cell-ts mono", formatTimestamp(run.ts)));
        }
        const crewLabel = typeof run.crew === "string" ? run.crew.trim() : "";
        if (crewLabel) {
          const projectCell = el("td", "cell-project mono");
          projectCell.appendChild(document.createTextNode(run.project || "—"));
          const crewTag = el("span", "run-crew-tag mono", crewLabel);
          crewTag.setAttribute("data-crew-label", "true");
          projectCell.appendChild(crewTag);
          row.appendChild(projectCell);
        } else {
          row.appendChild(el("td", "cell-project mono", run.project || "—"));
        }

        const statusCell = el("td");
        statusCell.appendChild(
          el(
            "span",
            `badge badge-${runStatusBadgeVariant(run.status)}`,
            run.status ? String(run.status).toUpperCase() : "—"
          )
        );
        row.appendChild(statusCell);

        const dupIdx = nextDuplicateIndex(seenSignatures, buildRunSignature(run));
        const notesCell = el("td", "cell-notes");
        notesCell.appendChild(
          createClampableNote({
            text: run.notes,
            fallback: "—",
            clampLines: NOTE_CLAMP_2_LINES,
            maxChars: NOTE_CLAMP_2_CHARS,
            key: buildRunNoteKey(`agent-run:${agent.role}`, run, dupIdx),
            noteIdPrefix: `ag-run-${agent.role}`,
            activityRow: true,
            project: run.project || "",
          })
        );
        row.appendChild(notesCell);
        tbody.appendChild(row);
      }
    }
    table.appendChild(tbody);
    tableScroll.appendChild(table);

    let runsDisclosure = null;
    if (historyRuns.length > DEFAULT_AGENT_RUNS_LIMIT) {
      runsDisclosure = el("div", "table-disclosure-bar");
      runsDisclosure.appendChild(
        el(
          "span",
          "panel-meta mono",
          `Showing ${visibleHistoryRuns.length} of ${historyRuns.length} runs`
        )
      );
      const runsToggleBtn = el(
        "button",
        "btn-secondary btn-disclosure",
        runsExpanded ? "Show fewer" : `Show all ${historyRuns.length} runs`
      );
      runsToggleBtn.type = "button";
      runsToggleBtn.setAttribute("aria-expanded", String(runsExpanded));
      runsToggleBtn.addEventListener("click", () => {
        state.agentRunsExpanded[agent.role] = !state.agentRunsExpanded[agent.role];
        const latestAgent =
          (state.latestAgentByRole && state.latestAgentByRole[agent.role]) || agent;
        renderAgentView(latestAgent);
      });
      runsDisclosure.appendChild(runsToggleBtn);
    }

    if (typeof document.createDocumentFragment === "function") {
      const historyFrag = document.createDocumentFragment();
      historyFrag.appendChild(historySubHeader);
      historyFrag.appendChild(tableScroll);
      if (runsDisclosure) {
        historyFrag.appendChild(runsDisclosure);
      }
      swapChildren(historySub, historyFrag);
    } else if (runsDisclosure) {
      swapChildren(historySub, historySubHeader, tableScroll, runsDisclosure);
    } else {
      swapChildren(historySub, historySubHeader, tableScroll);
    }

    if (!hasLiveScaffold) {
      if (typeof document.createDocumentFragment === "function") {
        const rootFrag = document.createDocumentFragment();
        rootFrag.appendChild(summaryPanel);
        rootFrag.appendChild(subviewBar);
        rootFrag.appendChild(artifactPanel);
        rootFrag.appendChild(activityPanel);
        swapChildren(container, rootFrag);
      } else {
        swapChildren(container, summaryPanel, subviewBar, artifactPanel, activityPanel);
      }
    }

    if (activePreviewNode && !previewWasReusedInPlace) {
      if (
        !resetPreviewScroll &&
        prevPreviewState &&
        activeArtifact &&
        prevPreviewState.project === (activeArtifact.project || "") &&
        prevPreviewState.mode === currentPreviewMode
      ) {
        if (prevPreviewState.scrollTop > 0) {
          activePreviewNode.scrollTop = prevPreviewState.scrollTop;
        }
        if (prevPreviewState.scrollLeft > 0) {
          activePreviewNode.scrollLeft = prevPreviewState.scrollLeft;
        }
      } else {
        activePreviewNode.scrollTop = 0;
        activePreviewNode.scrollLeft = 0;
      }
    }

    if (prevActivityTableScrollTop > 0) {
      tableScroll.scrollTop = prevActivityTableScrollTop;
    }
    if (prevActivityTableScrollLeft > 0) {
      tableScroll.scrollLeft = prevActivityTableScrollLeft;
    }
    if (nextWorkloadsListNode && !preserveFrozenWorkloadsDom) {
      if (prevActivityWorkloadsScrollTop > 0) {
        nextWorkloadsListNode.scrollTop = prevActivityWorkloadsScrollTop;
      }
      if (prevActivityWorkloadsScrollLeft > 0) {
        nextWorkloadsListNode.scrollLeft = prevActivityWorkloadsScrollLeft;
      }
    }

    if (typeof syncAgentElapsedTicker === "function") {
      syncAgentElapsedTicker();
    }
  }

  function renderAgents(agentsPayload) {
    if (!agentsPayload || !Array.isArray(agentsPayload.agents)) {
      return;
    }
    state.latestAgents = agentsPayload;
    for (const agent of agentsPayload.agents) {
      renderAgentView(agent);
    }
    if (typeof syncAgentElapsedTicker === "function") {
      syncAgentElapsedTicker();
    }
  }

  function ticketStatusVariant(status) {
    const s = String(status || "").trim().toLowerCase();
    if (s === "done") return "ok";
    if (s === "blocked") return "danger";
    if (s === "in_progress" || s === "in_review") return "warn";
    if (s === "open") return "info";
    return "neutral";
  }

  const CREW_SOURCE_LABELS = Object.assign(Object.create(null), {
    autopilot: "Autopilot",
    ui: "Boss UI",
    cli: "CLI",
  });

  function formatCrewSourceLabel(source) {
    const key = source === null || source === undefined ? "" : String(source).trim().toLowerCase();
    return CREW_SOURCE_LABELS[key] || "CLI";
  }

  function normalizeTicketKey(ticketKey) {
    return typeof ticketKey === "string" ? ticketKey.trim().toUpperCase() : "";
  }

  function parseIsoTimestampMs(isoString) {
    if (typeof isoString !== "string" || !isoString.trim()) {
      return NaN;
    }
    const parsed = Date.parse(isoString);
    return Number.isFinite(parsed) ? parsed : NaN;
  }

  function crewSlotSortKey(crewId) {
    if (typeof crewId !== "string") {
      return 999;
    }
    const match = crewId.trim().match(/^crew\s+([1-9]\d*)$/i);
    return match ? Number(match[1]) : 999;
  }

  function getLiveCrewRuns() {
    const runs = state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
    return runs
      .filter((run) => run && run.status === "running")
      .sort((a, b) => {
        const slotDiff = crewSlotSortKey(a.crew_id) - crewSlotSortKey(b.crew_id);
        if (slotDiff !== 0) {
          return slotDiff;
        }
        const aStarted = typeof a.started_at === "string" ? a.started_at : "";
        const bStarted = typeof b.started_at === "string" ? b.started_at : "";
        return bStarted.localeCompare(aStarted);
      });
  }

  function getMaxConcurrentCrews() {
    const raw = state.latestCrew ? Number(state.latestCrew.max_concurrent_crews) : NaN;
    return Number.isFinite(raw) && raw >= 1 ? raw : 2;
  }

  function crewRunMatchesTicket(run, ticketOrId, ticketKey = null) {
    if (!run || typeof run !== "object") {
      return false;
    }
    let targetId = ticketOrId;
    let targetKey = ticketKey;
    if (ticketOrId && typeof ticketOrId === "object") {
      targetId = ticketOrId.id;
      targetKey = ticketOrId.ticket_key;
    }
    const normRunKey = normalizeTicketKey(run.ticket_key);
    const normTargetKey = normalizeTicketKey(targetKey);
    if (normRunKey && normTargetKey) {
      return normRunKey === normTargetKey;
    }
    if (
      targetId !== null &&
      targetId !== undefined &&
      run.ticket_id !== null &&
      run.ticket_id !== undefined
    ) {
      return String(run.ticket_id) === String(targetId);
    }
    return false;
  }

  function findLatestCrewRunForTicket(ticketOrId, ticketKey = null) {
    const runs = state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
    const runningMatch = runs.find(
      (run) => run && run.status === "running" && crewRunMatchesTicket(run, ticketOrId, ticketKey)
    );
    if (runningMatch) {
      return runningMatch;
    }
    return runs.find((run) => crewRunMatchesTicket(run, ticketOrId, ticketKey)) || null;
  }

  function isTicketStatusReopenable(status) {
    return REOPENABLE_TICKET_STATUSES.has(String(status || "").trim().toLowerCase());
  }

  function buildCrewRunFingerprint(run) {
    if (!run) {
      return "";
    }
    return [
      normalizeTicketKey(run.ticket_key),
      String(run.ticket_id ?? ""),
      String(run.started_at || ""),
      String(run.finished_at || ""),
      String(run.pid ?? ""),
      String(run.log_file || ""),
      String(run.crew_id || ""),
      String(run.exit_code ?? ""),
      String(run.failure_reason || ""),
      String(run.friction_summary || ""),
    ].join("|");
  }

  function clearReopenedSuppressionForRunningCrews(crewPayload) {
    const runs = crewPayload && Array.isArray(crewPayload.runs) ? crewPayload.runs : [];
    for (const run of runs) {
      if (!run || run.status !== "running") {
        continue;
      }
      if (run.ticket_id !== null && run.ticket_id !== undefined) {
        const key = String(run.ticket_id);
        delete state.bossReopenedSuppressedRuns[key];
        delete state.bossDismissedFrictionRuns[key];
      }
      const matchedTicket = findTicketInListForRun(run);
      if (matchedTicket && matchedTicket.id !== null && matchedTicket.id !== undefined) {
        const key = String(matchedTicket.id);
        delete state.bossReopenedSuppressedRuns[key];
        delete state.bossDismissedFrictionRuns[key];
      }
    }
  }

  function clearBossCrewNoticeTimer(ticketIdKey) {
    const key = String(ticketIdKey ?? "");
    if (!key) {
      return;
    }
    const timerId = state.bossCrewNoticeTimers[key];
    if (timerId !== undefined && timerId !== null) {
      const clearFn =
        typeof window.clearTimeout === "function" ? window.clearTimeout : clearTimeout;
      clearFn(timerId);
      delete state.bossCrewNoticeTimers[key];
    }
  }

  function clearBossCrewNotice(ticketIdKey) {
    const key = String(ticketIdKey ?? "");
    if (!key) {
      return;
    }
    clearBossCrewNoticeTimer(key);
    delete state.bossCrewNotices[key];
  }

  function clearTransientReopenNotices(exceptTicketIdKey = null) {
    const exceptKey =
      exceptTicketIdKey !== null && exceptTicketIdKey !== undefined
        ? String(exceptTicketIdKey)
        : null;
    for (const key of Object.keys(state.bossCrewNotices)) {
      if (exceptKey !== null && key === exceptKey) {
        continue;
      }
      const entry = state.bossCrewNotices[key];
      if (entry && entry.isTransientReopenNotice) {
        clearBossCrewNotice(key);
      }
    }
  }

  function setBossCrewNotice(ticketIdKey, entry, { autoDismissMs = 0 } = {}) {
    const key = String(ticketIdKey ?? "");
    if (!key) {
      return;
    }
    clearBossCrewNoticeTimer(key);
    if (!entry || !entry.message) {
      delete state.bossCrewNotices[key];
      return;
    }
    state.bossCrewNotices[key] = entry;
    if (autoDismissMs > 0) {
      const scheduleFn =
        typeof window.setTimeout === "function" ? window.setTimeout : setTimeout;
      state.bossCrewNoticeTimers[key] = scheduleFn(() => {
        delete state.bossCrewNoticeTimers[key];
        if (state.bossCrewNotices[key] === entry) {
          delete state.bossCrewNotices[key];
          if (
            state.selectedBossTicketDetail &&
            String(state.selectedBossTicketDetail.id) === key &&
            String(state.selectedBossTicketId) === key
          ) {
            syncBossCrewNotice(state.selectedBossTicketDetail);
          }
        }
      }, autoDismissMs);
    }
  }

  const WORKFLOW_REOPEN_BOUNDARY_RE =
    /\bfrom\s+`?(?:done|blocked)`?\s+to\s+`?(?:open|in[_ ]progress)`?\b|\b`?(?:done|blocked)`?\s*(?:->|→)\s*`?(?:open|in[_ ]progress)`?\b/i;

  function findWorkflowReopenBoundary(detail) {
    if (!detail || !Array.isArray(detail.context) || detail.context.length === 0) {
      return { index: -1, entry: null, timestampMs: Number.NaN };
    }
    for (let idx = detail.context.length - 1; idx >= 0; idx -= 1) {
      const entry = detail.context[idx];
      if (!entry || typeof entry !== "object") {
        continue;
      }
      const kind = String(entry.kind || "").trim().toLowerCase();
      if (kind !== "status_change") {
        continue;
      }
      const content = typeof entry.content === "string" ? entry.content : "";
      if (WORKFLOW_REOPEN_BOUNDARY_RE.test(content)) {
        return {
          index: idx,
          entry,
          timestampMs: parseIsoTimestampMs(entry.created_at),
        };
      }
    }
    return { index: -1, entry: null, timestampMs: Number.NaN };
  }

  function isStalePreReopenRun(ticket, run, reopenBoundary = null) {
    if (!ticket || !run || run.status === "running") {
      return false;
    }
    const statusLower = String(ticket.status || "").trim().toLowerCase();
    if (statusLower === "open" && ticket.id !== null && ticket.id !== undefined) {
      const suppressed = state.bossReopenedSuppressedRuns[String(ticket.id)];
      if (
        suppressed &&
        suppressed.fingerprint &&
        buildCrewRunFingerprint(run) === suppressed.fingerprint
      ) {
        return true;
      }
    }
    const runTerminalTs = run.finished_at || run.updated_at || run.started_at;
    const runTerminalMs = parseIsoTimestampMs(runTerminalTs);
    const ticketUpdatedMs = parseIsoTimestampMs(ticket.updated_at);
    const boundary = reopenBoundary || findWorkflowReopenBoundary(ticket);
    if (boundary.index >= 0) {
      if (!Number.isFinite(runTerminalMs)) {
        return true;
      }
      if (Number.isFinite(boundary.timestampMs)) {
        if (runTerminalMs <= boundary.timestampMs) {
          return true;
        }
      } else if (
        (Number.isFinite(ticketUpdatedMs) && runTerminalMs <= ticketUpdatedMs) ||
        statusLower === "open"
      ) {
        return true;
      }
    }
    if (statusLower === "open") {
      if (Number.isFinite(ticketUpdatedMs) && Number.isFinite(runTerminalMs)) {
        if (ticketUpdatedMs > runTerminalMs) {
          return true;
        }
      }
    }
    return false;
  }

  function isStalePreReopenFailure(ticket, run) {
    if (!ticket || !run || run.status !== "failed") {
      return false;
    }
    if (String(ticket.status || "").trim().toLowerCase() !== "open") {
      return false;
    }
    return isStalePreReopenRun(ticket, run);
  }

  function getEffectiveTicketRun(ticket) {
    const rawRun = findLatestCrewRunForTicket(ticket);
    if (!rawRun) {
      return null;
    }
    if (isStalePreReopenRun(ticket, rawRun)) {
      return null;
    }
    return rawRun;
  }

  function findTicketInListForRun(run) {
    const allTickets =
      state.latestTickets && Array.isArray(state.latestTickets.tickets)
        ? state.latestTickets.tickets
        : [];
    if (!run) {
      return null;
    }
    const targetKey = normalizeTicketKey(run.ticket_key);
    if (targetKey) {
      const byKey = allTickets.find((t) => normalizeTicketKey(t.ticket_key) === targetKey);
      if (byKey) {
        return byKey;
      }
    }
    if (run.ticket_id !== null && run.ticket_id !== undefined) {
      return allTickets.find((t) => String(t.id) === String(run.ticket_id)) || null;
    }
    return null;
  }

  function pruneStaleLaunchNoticesForTicket(ticket) {
    if (!ticket || ticket.id === null || ticket.id === undefined) {
      return;
    }
    const key = String(ticket.id);
    const entry = state.bossCrewNotices[key];
    if (!entry || !entry.isLaunchNotice) {
      return;
    }
    const rawRun = findLatestCrewRunForTicket(ticket);
    const isTerminal = Boolean(rawRun && rawRun.status !== "running");
    const isReopenedIdle =
      String(ticket.status || "").trim().toLowerCase() === "open" &&
      (!rawRun || rawRun.status !== "running");
    if (isTerminal || isReopenedIdle) {
      clearBossCrewNotice(key);
    }
  }

  function pruneAllStaleLaunchNotices() {
    const allTickets =
      state.latestTickets && Array.isArray(state.latestTickets.tickets)
        ? state.latestTickets.tickets
        : [];
    for (const ticket of allTickets) {
      pruneStaleLaunchNoticesForTicket(ticket);
    }
    if (state.selectedBossTicketDetail) {
      pruneStaleLaunchNoticesForTicket(state.selectedBossTicketDetail);
    }
    for (const ticketIdKey of Object.keys(state.bossCrewNotices)) {
      const entry = state.bossCrewNotices[ticketIdKey];
      if (!entry || !entry.isLaunchNotice) {
        continue;
      }
      const matchedRun = findLatestCrewRunForTicket(ticketIdKey, entry.ticketKey || null);
      if (matchedRun && matchedRun.status !== "running") {
        clearBossCrewNotice(ticketIdKey);
      }
    }
  }

  function isResearchProject(project) {
    return typeof project === "string" && project.trim().toLowerCase() === "research";
  }

  function isResearchRun(run) {
    if (!run || typeof run !== "object") {
      return false;
    }
    if (isResearchProject(run.project)) {
      return true;
    }
    const stage =
      typeof run.current_stage === "string" ? run.current_stage.trim().toUpperCase() : "";
    if (stage === "RESEARCH") {
      return true;
    }
    if (
      Array.isArray(run.stage_history) &&
      run.stage_history.some(
        (step) =>
          step &&
          typeof step.stage === "string" &&
          step.stage.trim().toUpperCase() === "RESEARCH"
      )
    ) {
      return true;
    }
    return false;
  }

  function inferRolesAndCycleFromStage(run) {
    const roles = Array.isArray(run && run.active_roles) ? run.active_roles.slice() : [];
    const stage = String((run && run.current_stage) || "").trim().toUpperCase();
    let cycle = run ? run.current_cycle : null;
    if (roles.length === 0 && stage) {
      if (stage.includes("QA-C")) {
        roles.push("qa");
      }
      if (stage.includes("UI-GRADER-C")) {
        roles.push("ui-grader");
      }
      if (stage.includes("DEV-C")) {
        roles.push("dev");
      }
      if (stage === "UI-DESIGNER") {
        roles.push("ui-designer");
      }
      if (stage === "BOSS-PLAN" || stage === "BOSS-SHIP" || stage === "RESEARCH") {
        roles.push("boss");
      }
    } else if (roles.length === 0 && isResearchRun(run)) {
      roles.push("boss");
    }
    if ((cycle === null || cycle === undefined) && stage) {
      const m = stage.match(/-C([1-9]\d*)\b/);
      if (m) {
        cycle = Number(m[1]);
      }
    }
    return { roles, stage, cycle };
  }

  function formatCrewLiveActorLabel(run) {
    if (!run || run.status !== "running") {
      return "Starting…";
    }
    const { roles, stage, cycle } = inferRolesAndCycleFromStage(run);
    if (stage === "RESEARCH" || isResearchRun(run)) {
      return "Research";
    }
    const maxCycles = run.max_cycles || 3;
    const cycleSuffix = cycle !== null && cycle !== undefined ? ` · C${cycle}/${maxCycles}` : "";

    const hasQa = roles.includes("qa");
    const hasUi = roles.includes("ui-grader");
    if (hasQa && hasUi) {
      return `QA + UI${cycleSuffix}`;
    }
    if (hasQa) {
      return `QA${cycleSuffix}`;
    }
    if (hasUi) {
      return `UI${cycleSuffix}`;
    }
    if (roles.includes("dev")) {
      return `Dev${cycleSuffix}`;
    }
    if (roles.includes("ui-designer")) {
      return "Design";
    }
    if (roles.includes("boss")) {
      if (stage === "BOSS-SHIP") {
        return "Boss · Ship";
      }
      if (stage === "BOSS-PLAN") {
        return "Boss · Plan";
      }
      return "Boss";
    }
    return "Starting…";
  }

  function formatCrewCompactStageLabel(run) {
    if (!run || run.status !== "running") {
      return "Running";
    }
    const { roles, stage, cycle } = inferRolesAndCycleFromStage(run);
    if (stage === "RESEARCH" || isResearchRun(run)) {
      return "Research";
    }
    const cSuffix = cycle !== null && cycle !== undefined ? ` C${cycle}` : "";
    const hasQa = roles.includes("qa");
    const hasUi = roles.includes("ui-grader");
    if (hasQa && hasUi) {
      return `QA+UI${cSuffix}`;
    }
    if (hasQa) {
      return `QA${cSuffix}`;
    }
    if (hasUi) {
      return `UI${cSuffix}`;
    }
    if (roles.includes("dev")) {
      return `Dev${cSuffix}`;
    }
    if (roles.includes("ui-designer")) {
      return "Design";
    }
    if (roles.includes("boss")) {
      if (stage === "BOSS-SHIP") {
        return "Boss Ship";
      }
      if (stage === "BOSS-PLAN") {
        return "Boss Plan";
      }
      return "Boss";
    }
    return "Starting…";
  }

  function formatTicketCardCrewBadgeLabel(run) {
    const slot = run && typeof run.crew_id === "string" ? run.crew_id.trim() : "";
    if (slot) {
      return `${slot} · ${formatCrewCompactStageLabel(run)}`;
    }
    return formatCrewLiveActorLabel(run);
  }

  function formatSelectedHeaderCrewBadgeLabel(run) {
    const stageLabel = formatCrewLiveActorLabel(run);
    const slot = run && typeof run.crew_id === "string" ? run.crew_id.trim() : "";
    return slot ? `${slot} · ${stageLabel}` : stageLabel;
  }

  function formatCrewEnvLabel(run) {
    if (!run) {
      return "";
    }
    if (isResearchRun(run)) {
      return "read-only";
    }
    const mode = run.worktree ? "worktree" : "direct";
    if (run.ui_port) {
      return `${mode} · :${run.ui_port}`;
    }
    return mode;
  }

  function formatCrewOriginPortMeta(run) {
    if (!run) {
      return "";
    }
    if (isResearchRun(run)) {
      return [formatCrewSourceLabel(run.source), "read-only"].filter(Boolean).join(" · ");
    }
    const parts = [
      formatCrewSourceLabel(run.source),
      run.ui_port ? `:${run.ui_port}` : null,
    ].filter(Boolean);
    return parts.join(" · ");
  }

  function formatCrewRunLiveTooltip(run) {
    if (!run) {
      return "";
    }
    const research = isResearchRun(run);
    const stageText =
      research &&
      (!run.current_stage || String(run.current_stage).trim().toUpperCase() === "RESEARCH")
        ? "Research"
        : run.current_stage;
    const lines = [];
    const head = [
      run.crew_id,
      formatCrewSourceLabel(run.source),
      stageText,
      run.pid ? `PID ${run.pid}` : null,
    ]
      .filter(Boolean)
      .join(" · ");
    if (head) {
      lines.push(head);
    }
    if (research) {
      lines.push("Read-only research mode (no repository or worktree modifications)");
    } else {
      if (run.worktree) {
        lines.push(`Worktree: ${run.worktree}`);
      }
      if (run.branch) {
        lines.push(`Branch: ${run.branch}`);
      }
    }
    return lines.join("\n");
  }

  function formatCrewWorktreeTooltip(run) {
    if (!run) {
      return "";
    }
    const lines = [];
    if (isResearchRun(run)) {
      lines.push("Read-only research mode (no repository or worktree modifications)");
      if (run.pid) {
        lines.push(`PID ${run.pid}`);
      }
      return lines.join("\n");
    }
    if (run.worktree) {
      lines.push(`Worktree: ${run.worktree}`);
    } else {
      lines.push("Direct workspace checkout");
    }
    if (run.ui_port) {
      lines.push(`UI preview port: :${run.ui_port}`);
    }
    if (run.pid) {
      lines.push(`PID ${run.pid}`);
    }
    return lines.join("\n");
  }

  function formatStageTooltip(entries) {
    if (!entries || entries.length === 0) {
      return "";
    }
    return entries
      .map((entry) => {
        const parts = [entry.stage];
        if (entry.verdict) {
          parts.push(`verdict=${entry.verdict}`);
        }
        if (entry.exit_code !== null && entry.exit_code !== undefined) {
          parts.push(`exit=${entry.exit_code}`);
        }
        if (entry.started_at) {
          parts.push(`started ${formatTimestamp(entry.started_at)}`);
        }
        if (entry.finished_at) {
          parts.push(`finished ${formatTimestamp(entry.finished_at)}`);
        }
        return parts.join(" · ");
      })
      .join("\n");
  }

  function computeCrewPipelineSteps(ticketRun) {
    const history =
      ticketRun && Array.isArray(ticketRun.stage_history) ? ticketRun.stage_history : [];
    const maxCycles = (ticketRun && ticketRun.max_cycles) || 3;
    const isRunActive = Boolean(ticketRun && ticketRun.status === "running");

    if (ticketRun && isResearchRun(ticketRun)) {
      let researchEntry = null;
      for (let i = history.length - 1; i >= 0; i -= 1) {
        const item = history[i];
        if (
          item &&
          ((typeof item.stage === "string" && item.stage.trim().toUpperCase() === "RESEARCH") ||
            item.step === "boss")
        ) {
          researchEntry = item;
          break;
        }
      }
      const researchEntries = researchEntry ? [researchEntry] : [];
      const researchStep = {
        key: "research",
        title: "Research",
        state: "pending",
        sub: "Pending",
        entries: researchEntries,
      };
      const reportStep = {
        key: "report",
        title: "Report",
        state: "pending",
        sub: "Pending",
        entries: [],
      };
      if (isRunActive) {
        researchStep.state = "active";
        researchStep.sub = "read-only";
      } else if (ticketRun.status === "succeeded") {
        researchStep.state = "passed";
        researchStep.sub = "Done";
        reportStep.state = "passed";
        reportStep.sub = "Attached";
      } else if (
        ticketRun.status === "failed" ||
        (researchEntry && researchEntry.status === "failed")
      ) {
        const resolvedExit =
          researchEntry && researchEntry.exit_code !== null && researchEntry.exit_code !== undefined
            ? researchEntry.exit_code
            : ticketRun.exit_code;
        researchStep.state = "failed";
        researchStep.sub =
          resolvedExit !== null && resolvedExit !== undefined ? `Exit ${resolvedExit}` : "Failed";
        reportStep.state = "skipped";
        reportStep.sub = "Skipped";
      } else if (researchEntry && (researchEntry.status === "passed" || researchEntry.status === "completed")) {
        researchStep.state = "passed";
        researchStep.sub = "Done";
        reportStep.state = "passed";
        reportStep.sub = "Attached";
      }
      return [researchStep, reportStep];
    }

    const latestByStep = (stepName) => {
      for (let i = history.length - 1; i >= 0; i -= 1) {
        if (history[i].step === stepName) {
          return history[i];
        }
      }
      return null;
    };

    // 1. Boss (BOSS-PLAN)
    const bossEntry = latestByStep("boss");
    let bossStep = { key: "boss", title: "Boss", state: "pending", sub: "Pending", entries: [] };
    if (bossEntry) {
      bossStep.entries = [bossEntry];
      if (bossEntry.status === "running" && isRunActive) {
        bossStep.state = "active";
        bossStep.sub = "Plan";
      } else if (bossEntry.status === "failed") {
        bossStep.state = "failed";
        bossStep.sub =
          bossEntry.exit_code !== null && bossEntry.exit_code !== undefined
            ? `Exit ${bossEntry.exit_code}`
            : "Failed";
      } else if (bossEntry.status === "passed" || bossEntry.status === "completed") {
        bossStep.state = "passed";
        bossStep.sub = "Done";
      }
    }

    // 2. Design (UI-DESIGNER)
    const designEntry = latestByStep("design");
    const progressedPastDesign = history.some(
      (item) => item.step === "dev" || item.step === "verify" || item.step === "ship"
    );
    let designStep = {
      key: "design",
      title: "Design",
      state: "pending",
      sub: "Pending",
      entries: [],
    };
    if (designEntry) {
      designStep.entries = [designEntry];
      if (designEntry.status === "running" && isRunActive) {
        designStep.state = "active";
        designStep.sub = "Active";
      } else if (designEntry.status === "failed") {
        designStep.state = "failed";
        designStep.sub =
          designEntry.exit_code !== null && designEntry.exit_code !== undefined
            ? `Exit ${designEntry.exit_code}`
            : "Failed";
      } else if (designEntry.status === "passed" || designEntry.status === "completed") {
        designStep.state = "passed";
        designStep.sub = "Done";
      } else if (designEntry.status === "skipped") {
        designStep.state = "skipped";
        designStep.sub = "Skipped";
      }
    } else if ((ticketRun && ticketRun.skip_ui) || progressedPastDesign) {
      designStep.state = "skipped";
      designStep.sub = "Skipped";
    }

    // 3. Dev (latest DEV-C#)
    const devEntry = latestByStep("dev");
    let devStep = { key: "dev", title: "Dev", state: "pending", sub: "Pending", entries: [] };
    if (devEntry) {
      devStep.entries = [devEntry];
      const cLabel = devEntry.cycle !== null && devEntry.cycle !== undefined ? `C${devEntry.cycle}` : "C1";
      if (devEntry.status === "running" && isRunActive) {
        devStep.state = "active";
        devStep.sub =
          devEntry.cycle !== null && devEntry.cycle !== undefined
            ? `C${devEntry.cycle}/${maxCycles}`
            : "Active";
      } else if (devEntry.status === "failed") {
        devStep.state = "failed";
        devStep.sub =
          devEntry.exit_code !== null && devEntry.exit_code !== undefined
            ? `Exit ${devEntry.exit_code}`
            : `${cLabel} fail`;
      } else if (devEntry.status === "passed" || devEntry.status === "completed") {
        devStep.state = "passed";
        devStep.sub = `${cLabel} ok`;
      }
    }

    // 4. QA/UI (latest verify cycle)
    const verifyEntries = history.filter((item) => item.step === "verify");
    let verifyStep = {
      key: "verify",
      title: "QA/UI",
      state: "pending",
      sub: "Pending",
      entries: [],
    };
    if (verifyEntries.length > 0) {
      let latestCycle = verifyEntries[verifyEntries.length - 1].cycle;
      for (const item of verifyEntries) {
        if (item.cycle !== null && item.cycle !== undefined) {
          if (latestCycle === null || latestCycle === undefined || item.cycle > latestCycle) {
            latestCycle = item.cycle;
          }
        }
      }
      const latestVerifyEntries = verifyEntries.filter((item) => item.cycle === latestCycle);
      verifyStep.entries = latestVerifyEntries;
      const cTag = latestCycle !== null && latestCycle !== undefined ? `C${latestCycle}` : "C1";
      const runningVerify = isRunActive
        ? latestVerifyEntries.filter((item) => item.status === "running")
        : [];
      if (runningVerify.length > 0) {
        const qaActive = runningVerify.some((item) => item.role === "qa");
        const uiActive = runningVerify.some((item) => item.role === "ui-grader");
        verifyStep.state = "active";
        if (qaActive && uiActive) {
          verifyStep.sub = `QA+UI · ${cTag}`;
        } else if (qaActive) {
          verifyStep.sub = `QA · ${cTag}`;
        } else {
          verifyStep.sub = `UI · ${cTag}`;
        }
      } else if (
        latestVerifyEntries.some((item) => item.verdict === "fail" || item.status === "failed")
      ) {
        verifyStep.state = "failed";
        verifyStep.sub = `${cTag} fail`;
      } else if (
        latestVerifyEntries.every(
          (item) =>
            item.status === "passed" ||
            (item.status === "completed" && ticketRun && ticketRun.status === "succeeded")
        )
      ) {
        verifyStep.state = "passed";
        verifyStep.sub = `${cTag} pass`;
      } else if (latestVerifyEntries.some((item) => item.status === "completed")) {
        if (isRunActive) {
          verifyStep.state = "active";
          verifyStep.sub = `${cTag}…`;
        } else {
          verifyStep.state = "failed";
          verifyStep.sub = `${cTag} fail`;
        }
      }
    }

    // 5. Ship (BOSS-SHIP)
    const shipEntry = latestByStep("ship");
    let shipStep = { key: "ship", title: "Ship", state: "pending", sub: "Pending", entries: [] };
    if (shipEntry) {
      shipStep.entries = [shipEntry];
      if (shipEntry.status === "running" && isRunActive) {
        shipStep.state = "active";
        shipStep.sub = "Ship";
      } else if (shipEntry.status === "failed") {
        shipStep.state = "failed";
        shipStep.sub =
          shipEntry.exit_code !== null && shipEntry.exit_code !== undefined
            ? `Exit ${shipEntry.exit_code}`
            : "Failed";
      } else if (shipEntry.status === "passed" || shipEntry.status === "completed") {
        shipStep.state = "passed";
        shipStep.sub = "Shipped";
      }
    }

    return [bossStep, designStep, devStep, verifyStep, shipStep];
  }

  const STEPPER_STATE_GLYPHS = {
    pending: "○",
    active: "●",
    passed: "✓",
    failed: "✕",
    skipped: "–",
  };

  const WORKFLOW_MAX_EXPLICIT_CYCLE = 20;
  const WORKFLOW_TOOLTIP_MAX_CHARS = 160;
  const WORKFLOW_TERMINAL_STATUS_CHANGE_RE =
    /\bto\s+`?(?:done|blocked)`?\b|(?:->|→)\s*`?(?:done|blocked)`?\b/i;

  function createWorkflowSvgEl(tag, attrs = {}) {
    const node =
      typeof document.createElementNS === "function"
        ? document.createElementNS(SVG_NS, tag)
        : document.createElement(tag);
    for (const [key, val] of Object.entries(attrs)) {
      if (val !== null && val !== undefined && typeof node.setAttribute === "function") {
        node.setAttribute(key, String(val));
      }
    }
    return node;
  }

  function isDesignArtifactEntry(entry) {
    if (!entry || typeof entry !== "object") {
      return false;
    }
    const kind = String(entry.kind || "").trim().toLowerCase();
    if (kind !== "artifact") {
      return false;
    }
    const artifactPath = String(entry.artifact_path || "").trim().toLowerCase();
    if (artifactPath && /(?:^|[\\/])design\.md$/.test(artifactPath)) {
      return true;
    }
    const role = String(entry.role || "").trim().toLowerCase();
    if (role === "ui-designer") {
      return true;
    }
    const content = typeof entry.content === "string" ? entry.content : "";
    const firstNonEmpty = content
      .replace(/\r\n?/g, "\n")
      .split("\n")
      .map((line) => line.trim())
      .find(Boolean);
    return Boolean(firstNonEmpty && /^#\s*design\b/i.test(firstNonEmpty));
  }

  function getScopedWorkflowContextEntries(detail, reopenBoundary = null) {
    if (!detail || !Array.isArray(detail.context) || detail.context.length === 0) {
      return [];
    }
    const boundary = reopenBoundary || findWorkflowReopenBoundary(detail);
    const scoped = [];
    for (let idx = boundary.index + 1; idx < detail.context.length; idx += 1) {
      const entry = detail.context[idx];
      if (entry && typeof entry === "object") {
        scoped.push({ entry, contextIndex: idx });
      }
    }
    return scoped;
  }

  function parseWorkflowCycleHint(content) {
    const parsed = parseReportCycleNumber(content);
    if (Number.isInteger(parsed) && parsed >= 1 && parsed <= WORKFLOW_MAX_EXPLICIT_CYCLE) {
      return parsed;
    }
    return null;
  }

  function sanitizeWorkflowTooltipSegment(raw, maxLen = 72) {
    const cleaned = String(raw || "")
      .replace(/[\u0000-\u001f\u007f]+/g, " ")
      .replace(/\s+/g, " ")
      .trim();
    if (!cleaned) {
      return "";
    }
    if (cleaned.length <= maxLen) {
      return cleaned;
    }
    return `${cleaned.slice(0, Math.max(1, maxLen - 1)).trimEnd()}…`;
  }

  function formatWorkflowTimestampSafe(rawTs) {
    const cleanTs = sanitizeWorkflowTooltipSegment(rawTs, 48);
    if (!cleanTs) {
      return "";
    }
    const parsed = new Date(cleanTs);
    if (Number.isNaN(parsed.getTime())) {
      return sanitizeWorkflowTooltipSegment(cleanTs, 36);
    }
    return sanitizeWorkflowTooltipSegment(formatTimestamp(cleanTs), 40);
  }

  function formatWorkflowNodeTooltip(node) {
    if (!node) {
      return "";
    }
    const line1 = sanitizeWorkflowTooltipSegment(`${node.fullLabel} — ${node.statusText}`, 68);
    const lines = [line1];
    const tsText = formatWorkflowTimestampSafe(node.timestamp);
    if (tsText) {
      lines.push(tsText);
    }
    if (node.entryMeta) {
      lines.push("Click to inspect in Full Timeline");
    } else if (node.detailNote) {
      const note = sanitizeWorkflowTooltipSegment(node.detailNote, 56);
      if (note) {
        lines.push(note);
      }
    }
    let joined = lines.slice(0, 3).join("\n");
    if (joined.length > WORKFLOW_TOOLTIP_MAX_CHARS) {
      joined = `${joined.slice(0, WORKFLOW_TOOLTIP_MAX_CHARS - 1).trimEnd()}…`;
    }
    return joined;
  }

  function deriveBossWorkflowGraph(detail, ticketRun = null) {
    if (!detail && !ticketRun) {
      return null;
    }
    const reopenBoundary = findWorkflowReopenBoundary(detail);
    const effectiveRun = isStalePreReopenRun(detail, ticketRun, reopenBoundary) ? null : ticketRun;
    if ((detail && isResearchProject(detail.project)) || (effectiveRun && isResearchRun(effectiveRun))) {
      return null;
    }

    const detailStatus = String((detail && detail.status) || "").trim().toLowerCase();
    const scopedEntries = getScopedWorkflowContextEntries(detail, reopenBoundary);
    const history =
      effectiveRun && Array.isArray(effectiveRun.stage_history)
        ? effectiveRun.stage_history.filter((item) => item && typeof item === "object")
        : [];
    const isLive = Boolean(effectiveRun && effectiveRun.status === "running");
    const inferredLive = effectiveRun
      ? inferRolesAndCycleFromStage(effectiveRun)
      : { roles: [], stage: "", cycle: null };
    const activeRoles = isLive ? inferredLive.roles : [];
    const currentStageUpper = inferredLive.stage || "";

    let specEntryMeta = null;
    let designEntryMeta = null;
    let latestGitEventMeta = null;
    let latestTerminalStatusMeta = null;
    const cycleMap = new Map();

    const ensureCycleBucket = (cycleNum) => {
      if (!cycleMap.has(cycleNum)) {
        cycleMap.set(cycleNum, {
          cycle: cycleNum,
          devEntryMeta: null,
          qaEntryMeta: null,
          uiEntryMeta: null,
          devStage: null,
          qaStage: null,
          uiStage: null,
        });
      }
      return cycleMap.get(cycleNum);
    };

    let inferredCycle = 0;
    for (const item of scopedEntries) {
      const entry = item.entry;
      const kind = String(entry.kind || "").trim().toLowerCase();
      const content = typeof entry.content === "string" ? entry.content : "";

      if (kind === "spec") {
        specEntryMeta = item;
        continue;
      }
      if (isDesignArtifactEntry(entry)) {
        designEntryMeta = item;
        continue;
      }
      if (kind === "handoff") {
        const explicit = parseWorkflowCycleHint(content);
        let targetCycle = explicit;
        if (targetCycle === null) {
          targetCycle = inferredCycle > 0 ? inferredCycle : 1;
          while (cycleMap.has(targetCycle) && cycleMap.get(targetCycle).devEntryMeta) {
            targetCycle += 1;
          }
          if (cycleMap.has(targetCycle)) {
            const existing = cycleMap.get(targetCycle);
            if (existing.qaEntryMeta || existing.uiEntryMeta) {
              targetCycle += 1;
            }
          }
        }
        inferredCycle = Math.max(inferredCycle, targetCycle);
        ensureCycleBucket(targetCycle).devEntryMeta = item;
        continue;
      }
      if (kind === "qa_report") {
        const explicit = parseWorkflowCycleHint(content);
        let targetCycle = explicit;
        if (targetCycle === null) {
          targetCycle = inferredCycle > 0 ? inferredCycle : 1;
          while (cycleMap.has(targetCycle) && cycleMap.get(targetCycle).qaEntryMeta) {
            targetCycle += 1;
          }
        }
        inferredCycle = Math.max(inferredCycle, targetCycle);
        ensureCycleBucket(targetCycle).qaEntryMeta = item;
        continue;
      }
      if (kind === "ui_grade") {
        const explicit = parseWorkflowCycleHint(content);
        let targetCycle = explicit;
        if (targetCycle === null) {
          targetCycle = inferredCycle > 0 ? inferredCycle : 1;
          while (cycleMap.has(targetCycle) && cycleMap.get(targetCycle).uiEntryMeta) {
            targetCycle += 1;
          }
        }
        inferredCycle = Math.max(inferredCycle, targetCycle);
        ensureCycleBucket(targetCycle).uiEntryMeta = item;
        continue;
      }
      if (kind === "git_event") {
        latestGitEventMeta = item;
        continue;
      }
      if (kind === "status_change" && WORKFLOW_TERMINAL_STATUS_CHANGE_RE.test(content)) {
        latestTerminalStatusMeta = item;
      }
    }

    const hasWorkflowContextActivity = Boolean(
      specEntryMeta || designEntryMeta || cycleMap.size > 0 || latestGitEventMeta
    );
    if (!hasWorkflowContextActivity && !effectiveRun) {
      return null;
    }

    let bossStage = null;
    let designStage = null;
    let shipStage = null;
    for (const step of history) {
      const stepKey = String(step.step || "").trim().toLowerCase();
      const roleKey = String(step.role || "").trim().toLowerCase();
      const stageUpper = String(step.stage || "").trim().toUpperCase();
      if (stepKey === "boss" || stageUpper === "BOSS-PLAN") {
        bossStage = step;
      } else if (stepKey === "design" || roleKey === "ui-designer" || stageUpper === "UI-DESIGNER") {
        designStage = step;
      } else if (stepKey === "ship" || stageUpper === "BOSS-SHIP") {
        shipStage = step;
      } else if (stepKey === "dev" || roleKey === "dev") {
        const cNum =
          Number.isInteger(step.cycle) && step.cycle >= 1 && step.cycle <= WORKFLOW_MAX_EXPLICIT_CYCLE
            ? step.cycle
            : 1;
        ensureCycleBucket(cNum).devStage = step;
      } else if (stepKey === "verify" || roleKey === "qa" || roleKey === "ui-grader") {
        const cNum =
          Number.isInteger(step.cycle) && step.cycle >= 1 && step.cycle <= WORKFLOW_MAX_EXPLICIT_CYCLE
            ? step.cycle
            : 1;
        const bucket = ensureCycleBucket(cNum);
        if (roleKey === "ui-grader" || stageUpper.startsWith("UI-GRADER")) {
          bucket.uiStage = step;
        } else {
          bucket.qaStage = step;
        }
      }
    }

    const liveCycleNum =
      isLive &&
      Number.isInteger(inferredLive.cycle) &&
      inferredLive.cycle >= 1 &&
      inferredLive.cycle <= WORKFLOW_MAX_EXPLICIT_CYCLE
        ? inferredLive.cycle
        : null;
    if (
      liveCycleNum !== null &&
      (activeRoles.includes("dev") || activeRoles.includes("qa") || activeRoles.includes("ui-grader"))
    ) {
      ensureCycleBucket(liveCycleNum);
    }

    if (cycleMap.size === 0) {
      ensureCycleBucket(1);
    }

    const isNonSkippedStage = (stageObj) =>
      Boolean(stageObj && String(stageObj.status || "").trim().toLowerCase() !== "skipped");

    const cycleNumbers = Array.from(cycleMap.keys()).sort((a, b) => a - b);
    const hasDesign = Boolean(
      designEntryMeta ||
        isNonSkippedStage(designStage) ||
        (isLive && (activeRoles.includes("ui-designer") || currentStageUpper === "UI-DESIGNER"))
    );

    const hasAnyUiEvidence =
      (isLive && activeRoles.includes("ui-grader")) ||
      cycleNumbers.some((cNum) => {
        const b = cycleMap.get(cNum);
        return Boolean(b.uiEntryMeta || isNonSkippedStage(b.uiStage));
      });
    const skipUi = hasAnyUiEvidence
      ? false
      : Boolean(
          (effectiveRun && effectiveRun.skip_ui === true) ||
            (!effectiveRun && (detailStatus === "done" || detailStatus === "blocked"))
        );

    const hasAnyCycleProgress = cycleNumbers.some((cNum) => {
      const b = cycleMap.get(cNum);
      return Boolean(
        b.devEntryMeta ||
          b.qaEntryMeta ||
          b.uiEntryMeta ||
          b.devStage ||
          b.qaStage ||
          isNonSkippedStage(b.uiStage)
      );
    });
    const isShipActive = Boolean(
      isLive &&
        (currentStageUpper === "BOSS-SHIP" ||
          (shipStage && shipStage.status === "running") ||
          (activeRoles.includes("boss") && hasAnyCycleProgress && currentStageUpper !== "BOSS-PLAN"))
    );
    const isBlocked = detailStatus === "blocked";
    const isDone = Boolean(
      !isBlocked &&
        detailStatus !== "open" &&
        (detailStatus === "done" ||
          (effectiveRun && effectiveRun.status === "succeeded") ||
          (shipStage && (shipStage.status === "passed" || shipStage.status === "completed")))
    );
    const isRunFailed = Boolean(
      (effectiveRun && effectiveRun.status === "failed") || (shipStage && shipStage.status === "failed")
    );
    const isMergeConflict = Boolean(
      currentStageUpper === "MERGE-CONFLICT" ||
        (effectiveRun &&
          typeof effectiveRun.failure_reason === "string" &&
          /\bmerge\s+conflict\b/i.test(effectiveRun.failure_reason))
    );

    const makeNode = ({
      id,
      kind,
      label,
      fullLabel,
      state,
      statusText,
      cycle = null,
      verdict = null,
      entryMeta = null,
      timestamp = null,
      detailNote = "",
    }) => {
      const node = {
        id,
        kind,
        label,
        fullLabel,
        state,
        statusText,
        cycle,
        verdict,
        entryMeta,
        timestamp,
        detailNote,
        tooltip: "",
        ariaLabel: "",
      };
      node.tooltip = formatWorkflowNodeTooltip(node);
      const clickSuffix = entryMeta ? " — click to inspect in Full Timeline" : "";
      node.ariaLabel = `${fullLabel}: ${statusText}${clickSuffix}`;
      return node;
    };

    // 1. Boss Spec node
    const specActive = Boolean(
      isLive &&
        !isShipActive &&
        (currentStageUpper === "BOSS-PLAN" ||
          (bossStage && bossStage.status === "running") ||
          (activeRoles.includes("boss") && !hasAnyCycleProgress))
    );
    let specState = "pending";
    let specStatusText = "Pending";
    let specNote = "";
    if (specActive) {
      specState = "active";
      specStatusText = "Live";
      specNote = "Planning ticket specification";
    } else if (bossStage && bossStage.status === "failed") {
      specState = "failed";
      specStatusText = "Fail";
      specNote =
        bossStage.exit_code !== null && bossStage.exit_code !== undefined
          ? `Exit ${bossStage.exit_code}`
          : "Boss plan failed";
    } else if (
      specEntryMeta ||
      (bossStage && (bossStage.status === "passed" || bossStage.status === "completed")) ||
      hasDesign ||
      hasAnyCycleProgress ||
      isDone ||
      isShipActive
    ) {
      specState = "passed";
      specStatusText = "Done";
    }
    const specNode = makeNode({
      id: "spec",
      kind: "spec",
      label: "Spec",
      fullLabel: "Boss Spec",
      state: specState,
      statusText: specStatusText,
      entryMeta: specEntryMeta,
      timestamp:
        (specEntryMeta && specEntryMeta.entry.created_at) ||
        (bossStage && (bossStage.finished_at || bossStage.started_at)) ||
        null,
      detailNote: specNote,
    });

    const initialNodes = [specNode];

    // 2. Optional UI Design node
    if (hasDesign) {
      const designActive = Boolean(
        isLive &&
          (currentStageUpper === "UI-DESIGNER" ||
            activeRoles.includes("ui-designer") ||
            (designStage && designStage.status === "running"))
      );
      let designState = "pending";
      let designStatusText = "Pending";
      let designNote = "";
      if (designActive) {
        designState = "active";
        designStatusText = "Live";
        designNote = "Authoring DESIGN.md";
      } else if (designStage && designStage.status === "failed") {
        designState = "failed";
        designStatusText = "Fail";
        designNote =
          designStage.exit_code !== null && designStage.exit_code !== undefined
            ? `Exit ${designStage.exit_code}`
            : "UI Designer failed";
      } else if (designStage && designStage.status === "skipped" && !designEntryMeta) {
        designState = "skipped";
        designStatusText = "Skip";
        designNote = "UI Design skipped";
      } else if (
        designEntryMeta ||
        (designStage && (designStage.status === "passed" || designStage.status === "completed")) ||
        hasAnyCycleProgress ||
        isDone ||
        isShipActive
      ) {
        designState = "passed";
        designStatusText = "Done";
      }
      initialNodes.push(
        makeNode({
          id: "design",
          kind: "design",
          label: "Design",
          fullLabel: "UI Design",
          state: designState,
          statusText: designStatusText,
          entryMeta: designEntryMeta,
          timestamp:
            (designEntryMeta && designEntryMeta.entry.created_at) ||
            (designStage && (designStage.finished_at || designStage.started_at)) ||
            null,
          detailNote: designNote,
        })
      );
    }

    // 3. Cycles 1..N (Dev -> QA [+ UI])
    const cycles = [];
    for (let idx = 0; idx < cycleNumbers.length; idx += 1) {
      const cNum = cycleNumbers[idx];
      const bucket = cycleMap.get(cNum);
      const hasLaterCycle = idx < cycleNumbers.length - 1;
      const hasMeaningfulCycleUiStage = isNonSkippedStage(bucket.uiStage);
      const hasVerifyActivity = Boolean(
        bucket.qaEntryMeta ||
          bucket.uiEntryMeta ||
          bucket.qaStage ||
          hasMeaningfulCycleUiStage ||
          (isLive &&
            liveCycleNum === cNum &&
            (activeRoles.includes("qa") || activeRoles.includes("ui-grader")))
      );

      // Dev node
      const devActive = Boolean(
        isLive &&
          ((bucket.devStage && bucket.devStage.status === "running") ||
            (liveCycleNum === cNum && activeRoles.includes("dev")))
      );
      let devState = "pending";
      let devStatusText = "Pending";
      let devNote = "";
      if (devActive) {
        devState = "active";
        devStatusText = "Live";
        devNote = `Implementing Cycle ${cNum}`;
      } else if (bucket.devStage && bucket.devStage.status === "failed") {
        devState = "failed";
        devStatusText = "Fail";
        devNote =
          bucket.devStage.exit_code !== null && bucket.devStage.exit_code !== undefined
            ? `Exit ${bucket.devStage.exit_code}`
            : `Dev Cycle ${cNum} failed`;
      } else if (
        bucket.devEntryMeta ||
        (bucket.devStage && (bucket.devStage.status === "passed" || bucket.devStage.status === "completed")) ||
        hasVerifyActivity ||
        hasLaterCycle ||
        isDone ||
        isShipActive
      ) {
        devState = "passed";
        devStatusText = "Done";
      }

      const devNode = makeNode({
        id: `dev-c${cNum}`,
        kind: "dev",
        label: "Dev",
        fullLabel: `Dev · Cycle ${cNum}`,
        state: devState,
        statusText: devStatusText,
        cycle: cNum,
        entryMeta: bucket.devEntryMeta,
        timestamp:
          (bucket.devEntryMeta && bucket.devEntryMeta.entry.created_at) ||
          (bucket.devStage && (bucket.devStage.finished_at || bucket.devStage.started_at)) ||
          null,
        detailNote: devNote,
      });

      const buildVerifierNode = (gateKind, shortLabel, fullRoleLabel, entryMeta, stageObj, roleName) => {
        const content = entryMeta && typeof entryMeta.entry.content === "string" ? entryMeta.entry.content : "";
        const parsedVerdict = parseReportVerdict(content);
        const stageVerdict =
          stageObj && (stageObj.verdict === "pass" || stageObj.verdict === "fail")
            ? stageObj.verdict
            : null;
        const resolvedVerdict = parsedVerdict || stageVerdict;
        const gateActive = Boolean(
          isLive &&
            ((stageObj && stageObj.status === "running") ||
              (liveCycleNum === cNum && activeRoles.includes(roleName)))
        );

        let vState = "pending";
        let vStatusText = "Pending";
        let vNote = "";
        if (gateActive) {
          vState = "active";
          vStatusText = "Live";
          vNote = `Verifying Cycle ${cNum}`;
        } else if (resolvedVerdict === "fail" || (stageObj && stageObj.status === "failed")) {
          vState = "failed";
          vStatusText = "Fail";
          if (stageObj && stageObj.exit_code !== null && stageObj.exit_code !== undefined && stageObj.exit_code !== 0) {
            vNote = `Exit ${stageObj.exit_code}`;
          }
        } else if (resolvedVerdict === "pass" || (stageObj && stageObj.status === "passed")) {
          vState = "passed";
          vStatusText = "Pass";
        } else if (stageObj && stageObj.status === "skipped" && !entryMeta) {
          vState = "skipped";
          vStatusText = "Skip";
        } else if (entryMeta) {
          if (isDone || isShipActive) {
            vState = "passed";
            vStatusText = "Done";
          } else {
            vState = "pending";
            vStatusText = "Logged";
            vNote = "Verdict not parsed";
          }
        } else if (stageObj && stageObj.status === "completed") {
          if (isDone || isShipActive) {
            vState = "passed";
            vStatusText = "Pass";
          } else if (hasLaterCycle) {
            vState = "failed";
            vStatusText = "Fail";
          } else {
            vState = "passed";
            vStatusText = "Done";
          }
        }

        return makeNode({
          id: `${gateKind}-c${cNum}`,
          kind: gateKind,
          label: shortLabel,
          fullLabel: `${fullRoleLabel} · Cycle ${cNum}`,
          state: vState,
          statusText: vStatusText,
          cycle: cNum,
          verdict: resolvedVerdict,
          entryMeta,
          timestamp:
            (entryMeta && entryMeta.entry.created_at) ||
            (stageObj && (stageObj.finished_at || stageObj.started_at)) ||
            null,
          detailNote: vNote,
        });
      };

      const qaNode = buildVerifierNode("qa", "QA", "QA", bucket.qaEntryMeta, bucket.qaStage, "qa");
      const verifiers = [qaNode];
      const omitPastContextOnlyUi = Boolean(
        !effectiveRun &&
          !hasAnyUiEvidence &&
          hasLaterCycle &&
          !bucket.uiEntryMeta &&
          !hasMeaningfulCycleUiStage
      );
      const includeUiInCycle = Boolean(
        (!skipUi && !omitPastContextOnlyUi) ||
          bucket.uiEntryMeta ||
          hasMeaningfulCycleUiStage ||
          (isLive && liveCycleNum === cNum && activeRoles.includes("ui-grader"))
      );
      if (includeUiInCycle) {
        verifiers.push(
          buildVerifierNode("ui", "UI", "UI Grader", bucket.uiEntryMeta, bucket.uiStage, "ui-grader")
        );
      }

      const cycleFailed =
        devNode.state === "failed" || verifiers.some((vNode) => vNode.state === "failed");
      const cycleActive =
        devNode.state === "active" || verifiers.some((vNode) => vNode.state === "active");

      cycles.push({
        cycle: cNum,
        dev: devNode,
        verifiers,
        failed: cycleFailed,
        active: cycleActive,
      });
    }

    // 4. Explicit bounce edges between consecutive cycles
    const bounces = [];
    for (let idx = 0; idx < cycles.length - 1; idx += 1) {
      const curr = cycles[idx];
      const next = cycles[idx + 1];
      const failedVerifiers = curr.verifiers.filter((vNode) => vNode.state === "failed");
      const reasons = failedVerifiers.map((vNode) => vNode.label);
      const fromNode = failedVerifiers[0] || curr.verifiers[0] || curr.dev;
      const shortLabel =
        reasons.length >= 2
          ? "QA+UI ✕"
          : reasons.length === 1
            ? `${reasons[0]} ✕`
            : "Fix";
      const reasonText = reasons.length > 0 ? reasons.join(" + ") : "Fix loop";
      bounces.push({
        id: `bounce-c${curr.cycle}-c${next.cycle}`,
        fromCycle: curr.cycle,
        toCycle: next.cycle,
        fromNodeId: fromNode.id,
        toNodeId: next.dev.id,
        reasons: reasons.length > 0 ? reasons : ["Fix"],
        shortLabel,
        label: `Bounce C${curr.cycle} → C${next.cycle} (${reasonText})`,
      });
    }

    // 5. Terminal node (Ship / Done / Blocked / Aborted)
    const terminalEntryMeta = isDone
      ? latestGitEventMeta || latestTerminalStatusMeta || null
      : isBlocked || isRunFailed
        ? latestTerminalStatusMeta || latestGitEventMeta || null
        : null;
    const shipExitCode =
      shipStage && shipStage.exit_code !== null && shipStage.exit_code !== undefined
        ? shipStage.exit_code
        : effectiveRun && effectiveRun.exit_code !== null && effectiveRun.exit_code !== undefined
          ? effectiveRun.exit_code
          : null;
    let termLabel = "Ship";
    let termFullLabel = "Boss Ship";
    let termState = "pending";
    let termStatusText = "Pending";
    let termNote = "";

    if (isShipActive) {
      termLabel = "Ship";
      termFullLabel = "Boss Ship";
      termState = "active";
      termStatusText = "Live";
      termNote = "Merging and shipping ticket";
    } else if (isDone) {
      termLabel = "Ship";
      termFullLabel = "Ship / Done";
      termState = "passed";
      termStatusText = "Done";
    } else if (isBlocked) {
      termLabel = "Blocked";
      termFullLabel = isMergeConflict ? "Blocked · Merge Conflict" : "Blocked";
      termState = "failed";
      termStatusText = isMergeConflict ? "Conflict" : "Halted";
      if (effectiveRun && effectiveRun.failure_reason) {
        termNote = sanitizeWorkflowTooltipSegment(effectiveRun.failure_reason, 56);
      }
    } else if (isRunFailed) {
      termLabel = "Aborted";
      termFullLabel = "Run Aborted";
      termState = "failed";
      termStatusText = shipExitCode !== null ? `Exit ${shipExitCode}` : "Fail";
      if (effectiveRun && (effectiveRun.failure_reason || effectiveRun.friction_summary)) {
        termNote = sanitizeWorkflowTooltipSegment(
          effectiveRun.failure_reason || effectiveRun.friction_summary,
          56
        );
      }
    }

    const terminalNode = makeNode({
      id: "ship",
      kind: "ship",
      label: termLabel,
      fullLabel: termFullLabel,
      state: termState,
      statusText: termStatusText,
      entryMeta: terminalEntryMeta,
      timestamp:
        (terminalEntryMeta && terminalEntryMeta.entry.created_at) ||
        (shipStage && (shipStage.finished_at || shipStage.started_at)) ||
        (effectiveRun && effectiveRun.finished_at) ||
        (detail && detail.updated_at && (isDone || isBlocked) ? detail.updated_at : null),
      detailNote: termNote,
    });

    const allNodes = [
      ...initialNodes,
      ...cycles.flatMap((c) => [c.dev, ...c.verifiers]),
      terminalNode,
    ];
    const hasClickableNodes = allNodes.some((node) => Boolean(node.entryMeta));
    const cycleCount = cycles.length;
    const bounceCount = bounces.length;
    const cycleSummaryPart = cycleCount === 1 ? "1 cycle" : `${cycleCount} cycles`;
    let bounceSummaryPart = "";
    if (bounceCount > 0) {
      bounceSummaryPart = bounceCount === 1 ? "1 bounce" : `${bounceCount} bounces`;
    } else if (isLive) {
      bounceSummaryPart = "Live";
    } else if (terminalNode.state === "passed") {
      bounceSummaryPart = "Clean pass";
    } else if (terminalNode.state === "failed") {
      bounceSummaryPart = terminalNode.label;
    } else {
      bounceSummaryPart = "In progress";
    }

    return {
      ticketId:
        (detail && detail.id !== null && detail.id !== undefined ? detail.id : null) ??
        (effectiveRun && effectiveRun.ticket_id !== null && effectiveRun.ticket_id !== undefined
          ? effectiveRun.ticket_id
          : null),
      ticketKey: (detail && detail.ticket_key) || (effectiveRun && effectiveRun.ticket_key) || "",
      isLive,
      skipUi,
      hasDesign,
      initialNodes,
      cycles,
      bounces,
      terminal: terminalNode,
      summary: {
        cycleCount,
        bounceCount,
        text: `${cycleSummaryPart} · ${bounceSummaryPart}`,
        hasClickableNodes,
      },
    };
  }

  function buildWorkflowGraphFingerprint(graph) {
    if (!graph) {
      return "empty";
    }
    const parts = [
      `t:${graph.ticketId ?? ""}:${graph.ticketKey || ""}`,
      `s:${graph.summary.text}`,
      `d:${graph.hasDesign ? 1 : 0}:u:${graph.skipUi ? 1 : 0}`,
    ];
    const pushNode = (node) => {
      const entryId =
        node.entryMeta && node.entryMeta.entry
          ? `${node.entryMeta.entry.id ?? ""}@${node.entryMeta.contextIndex}`
          : "";
      parts.push(
        `n:${node.id}|${node.label}|${node.state}|${node.statusText}|${entryId}|${node.tooltip}`
      );
    };
    for (const node of graph.initialNodes) {
      pushNode(node);
    }
    for (const cyc of graph.cycles) {
      parts.push(`c:${cyc.cycle}:${cyc.failed ? 1 : 0}:${cyc.active ? 1 : 0}`);
      pushNode(cyc.dev);
      for (const vNode of cyc.verifiers) {
        pushNode(vNode);
      }
    }
    pushNode(graph.terminal);
    for (const bounce of graph.bounces) {
      parts.push(
        `b:${bounce.id}|${bounce.fromNodeId}|${bounce.toNodeId}|${bounce.shortLabel}|${bounce.label}`
      );
    }
    return parts.join(";;");
  }

  function ensureBossWorkflowGraphEl() {
    if (els.bossWorkflowGraph) {
      return els.bossWorkflowGraph;
    }
    const existing = document.getElementById("boss-workflow-graph");
    if (existing) {
      els.bossWorkflowGraph = existing;
      return existing;
    }
    if (!els.bossCrewStepper) {
      return null;
    }
    const created = el("div", "workflow-graph hidden");
    created.id = "boss-workflow-graph";
    created.setAttribute("role", "group");
    created.setAttribute("aria-label", "Crew workflow and cycle bounce graph");
    els.bossCrewStepper.appendChild(created);
    els.bossWorkflowGraph = created;
    return created;
  }

  function createWorkflowForwardArrowSvg() {
    const svg = createWorkflowSvgEl("svg", {
      class: "wf-arrow-svg",
      width: "14",
      height: "14",
      viewBox: "0 0 14 14",
      "aria-hidden": "true",
      focusable: "false",
    });
    svg.appendChild(
      createWorkflowSvgEl("path", {
        class: "wf-edge-line",
        d: "M 0 7 L 10 7",
      })
    );
    svg.appendChild(
      createWorkflowSvgEl("polygon", {
        class: "wf-edge-head",
        points: "9,3.5 14,7 9,10.5",
      })
    );
    return svg;
  }

  function createWorkflowForkSvg() {
    const svg = createWorkflowSvgEl("svg", {
      class: "wf-fork-svg",
      width: "18",
      height: "52",
      viewBox: "0 0 18 52",
      "aria-hidden": "true",
      focusable: "false",
    });
    svg.appendChild(
      createWorkflowSvgEl("path", {
        class: "wf-edge-line",
        d: "M 0 26 L 6 26 M 6 9 L 6 43 M 6 9 L 13 9 M 6 43 L 13 43",
      })
    );
    svg.appendChild(
      createWorkflowSvgEl("polygon", {
        class: "wf-edge-head",
        points: "12,6 17.5,9 12,12",
      })
    );
    svg.appendChild(
      createWorkflowSvgEl("polygon", {
        class: "wf-edge-head",
        points: "12,40 17.5,43 12,46",
      })
    );
    return svg;
  }

  function buildWorkflowBounceGeometry(x1, x2) {
    const startX = Number.isFinite(x1) ? x1 : 120;
    const endX = Number.isFinite(x2) ? x2 : 200;
    const span = endX - startX;
    const dir = span >= 0 ? 1 : -1;
    const r = Math.min(6, Math.abs(span) / 3);
    const yMid = 11;
    const d = `M ${startX.toFixed(1)} 0 L ${startX.toFixed(1)} ${(yMid - r).toFixed(1)} Q ${startX.toFixed(1)} ${yMid} ${(startX + dir * r).toFixed(1)} ${yMid} L ${(endX - dir * r).toFixed(1)} ${yMid} Q ${endX.toFixed(1)} ${yMid} ${endX.toFixed(1)} ${(yMid - r).toFixed(1)} L ${endX.toFixed(1)} 3.5`;
    const headPoints = `${(endX - 3.5).toFixed(1)},5.5 ${endX.toFixed(1)},0.5 ${(endX + 3.5).toFixed(1)},5.5`;
    const labelX = ((startX + endX) / 2).toFixed(1);
    return { d, headPoints, labelX };
  }

  function alignWorkflowBounceSvg(graphEl) {
    if (!graphEl || typeof graphEl.querySelector !== "function") {
      return false;
    }
    const canvas = graphEl.querySelector(".workflow-graph-canvas");
    const bounceSvg = graphEl.querySelector(".workflow-bounce-svg");
    if (!canvas || !bounceSvg || typeof canvas.getBoundingClientRect !== "function") {
      return false;
    }
    const canvasRect = canvas.getBoundingClientRect();
    if (!canvasRect || !Number.isFinite(canvasRect.width) || canvasRect.width <= 0) {
      if (typeof graphEl.setAttribute === "function") {
        graphEl.setAttribute("data-bounce-aligned", "0");
      }
      return false;
    }
    const totalW = Math.max(1, Math.round(canvasRect.width));
    bounceSvg.setAttribute("viewBox", `0 0 ${totalW} 24`);

    const groups =
      typeof bounceSvg.querySelectorAll === "function"
        ? Array.from(bounceSvg.querySelectorAll(".workflow-bounce-group"))
        : [];
    let allGroupsAligned = true;
    for (const grp of groups) {
      const fromId = grp.getAttribute("data-from-node");
      const toId = grp.getAttribute("data-to-node");
      if (!fromId || !toId) {
        continue;
      }
      const fromNode = canvas.querySelector(`[data-node-id="${fromId}"]`);
      const toNode = canvas.querySelector(`[data-node-id="${toId}"]`);
      if (
        !fromNode ||
        !toNode ||
        typeof fromNode.getBoundingClientRect !== "function" ||
        typeof toNode.getBoundingClientRect !== "function"
      ) {
        allGroupsAligned = false;
        continue;
      }
      const fromRect = fromNode.getBoundingClientRect();
      const toRect = toNode.getBoundingClientRect();
      if (!fromRect || !toRect || fromRect.width <= 0 || toRect.width <= 0) {
        allGroupsAligned = false;
        continue;
      }
      const x1 = fromRect.left - canvasRect.left + fromRect.width / 2;
      const x2 = toRect.left - canvasRect.left + toRect.width / 2;
      const geom = buildWorkflowBounceGeometry(x1, x2);
      const pathEl = grp.querySelector(".workflow-bounce-path");
      const headEl = grp.querySelector(".workflow-bounce-head");
      const labelEl = grp.querySelector(".workflow-bounce-label");
      if (pathEl) {
        pathEl.setAttribute("d", geom.d);
      }
      if (headEl) {
        headEl.setAttribute("points", geom.headPoints);
      }
      if (labelEl) {
        labelEl.setAttribute("x", geom.labelX);
      }
    }
    if (typeof graphEl.setAttribute === "function") {
      graphEl.setAttribute("data-bounce-aligned", allGroupsAligned ? "1" : "0");
    }
    return allGroupsAligned;
  }

  function scheduleWorkflowBounceAlignment(graphEl) {
    if (
      !graphEl ||
      (graphEl.classList && graphEl.classList.contains("hidden")) ||
      typeof graphEl.querySelector !== "function" ||
      !graphEl.querySelector(".workflow-bounce-svg")
    ) {
      return;
    }
    if (typeof requestAnimationFrame === "function") {
      requestAnimationFrame(() => {
        alignWorkflowBounceSvg(graphEl);
      });
    } else {
      alignWorkflowBounceSvg(graphEl);
    }
  }

  function renderBossWorkflowGraph(graph, detail) {
    const graphEl = ensureBossWorkflowGraphEl();
    if (!graphEl) {
      return;
    }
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

    const ticketIdKey =
      graph.ticketId !== null && graph.ticketId !== undefined
        ? String(graph.ticketId)
        : graph.ticketKey || "";
    const nextFingerprint = buildWorkflowGraphFingerprint(graph);
    const prevFingerprint =
      typeof graphEl.getAttribute === "function"
        ? graphEl.getAttribute("data-render-fingerprint") || ""
        : "";
    const prevTicketId =
      typeof graphEl.getAttribute === "function"
        ? graphEl.getAttribute("data-rendered-ticket-id") || ""
        : "";
    const isSameTicket = prevTicketId === ticketIdKey;

    graphEl.classList.remove("hidden");

    if (isSameTicket && prevFingerprint === nextFingerprint) {
      if (
        graph.bounces.length > 0 &&
        typeof graphEl.getAttribute === "function" &&
        graphEl.getAttribute("data-bounce-aligned") !== "1"
      ) {
        scheduleWorkflowBounceAlignment(graphEl);
      }
      return;
    }

    const existingRail =
      typeof graphEl.querySelector === "function"
        ? graphEl.querySelector(".workflow-graph-rail")
        : null;
    const prevRailScrollLeft =
      isSameTicket &&
      existingRail &&
      typeof existingRail.scrollLeft === "number" &&
      Number.isFinite(existingRail.scrollLeft)
        ? existingRail.scrollLeft
        : 0;

    // Header row
    const header = el("div", "workflow-graph-header");
    const headerLeft = el("div", "workflow-graph-header-left");
    headerLeft.appendChild(el("span", "workflow-graph-title", "Workflow"));
    const sep = el("span", "workflow-graph-sep", "·");
    sep.setAttribute("aria-hidden", "true");
    headerLeft.appendChild(sep);
    headerLeft.appendChild(el("span", "workflow-graph-meta mono", graph.summary.text));
    header.appendChild(headerLeft);
    if (graph.summary.hasClickableNodes) {
      header.appendChild(el("span", "workflow-graph-hint", "Click node to inspect"));
    }

    // Scrollable rail & canvas
    const rail = el("div", "workflow-graph-rail");
    rail.setAttribute("data-rendered-ticket-id", ticketIdKey);
    const canvas = el("div", "workflow-graph-canvas");
    const track = el("div", "workflow-graph-track");

    const renderNode = (node) => {
      const isClickable = Boolean(node.entryMeta);
      const tagName = isClickable ? "button" : "div";
      const cls = `wf-node crew-step-node is-${node.state}${isClickable ? " is-clickable" : ""}`;
      const nodeEl = el(tagName, cls);
      if (isClickable) {
        nodeEl.type = "button";
        nodeEl.addEventListener("click", () => {
          jumpToBossTimelineEntry(detail, node.entryMeta);
        });
      } else {
        nodeEl.tabIndex = 0;
      }
      nodeEl.setAttribute("data-node-id", node.id);
      nodeEl.setAttribute("data-node-kind", node.kind);
      nodeEl.setAttribute("data-state", node.state);
      if (node.cycle !== null && node.cycle !== undefined) {
        nodeEl.setAttribute("data-cycle", String(node.cycle));
      }
      if (node.state === "active") {
        nodeEl.setAttribute("aria-current", "step");
      }
      const statusLabel = node.durationSec !== undefined && node.durationSec !== null
        ? `${node.statusText} · ${formatCompactElapsed(node.durationSec)}`
        : node.statusText;
      const tipWithDur = node.durationSec !== undefined && node.durationSec !== null
        ? `${node.tooltip}\nDuration: ${formatCompactElapsed(node.durationSec)}`
        : node.tooltip;
      setCustomTooltip(nodeEl, tipWithDur, node.ariaLabel);

      const head = el("span", "wf-node-head");
      const glyph = el("span", "wf-node-glyph", STEPPER_STATE_GLYPHS[node.state] || "○");
      glyph.setAttribute("aria-hidden", "true");
      head.appendChild(glyph);
      head.appendChild(el("span", "wf-node-label", node.label));
      nodeEl.appendChild(head);
      nodeEl.appendChild(el("span", "wf-node-status mono", statusLabel));
      return nodeEl;
    };

    const runForGraph = detail ? getEffectiveTicketRun(detail) : null;
    const attachNodeDurations = (nodeObj) => {
      if (!nodeObj || !runForGraph) return;
      const sec = findStageTimingSeconds(runForGraph, nodeObj.kind, nodeObj.cycle);
      if (sec !== null) {
        nodeObj.durationSec = sec;
      }
    };
    for (const n of graph.initialNodes) attachNodeDurations(n);
    for (const c of graph.cycles) {
      attachNodeDurations(c.dev);
      for (const v of c.verifiers) attachNodeDurations(v);
    }
    attachNodeDurations(graph.terminal);

    // Initial nodes (Spec [+ Design])
    for (const initNode of graph.initialNodes) {
      track.appendChild(renderNode(initNode));
      track.appendChild(createWorkflowForwardArrowSvg());
    }

    // Cycle frames (C1..CN)
    const estimatedNodeCenters = Object.create(null);
    let cursorX = graph.initialNodes.length * (68 + 14);
    for (let idx = 0; idx < graph.cycles.length; idx += 1) {
      const cyc = graph.cycles[idx];
      const frameCls = `workflow-cycle-frame${cyc.failed ? " is-failed" : cyc.active ? " is-active" : ""}`;
      const frame = el("div", frameCls);
      frame.setAttribute("data-cycle", String(cyc.cycle));

      const tag = el("span", "workflow-cycle-tag mono", `C${cyc.cycle}`);
      tag.setAttribute("aria-hidden", "true");
      frame.appendChild(tag);

      frame.appendChild(renderNode(cyc.dev));
      estimatedNodeCenters[cyc.dev.id] = cursorX + 6 + 32;

      if (cyc.verifiers.length >= 2) {
        frame.appendChild(createWorkflowForkSvg());
      } else {
        frame.appendChild(createWorkflowForwardArrowSvg());
      }

      const stack = el("div", "workflow-verifiers-stack");
      for (const vNode of cyc.verifiers) {
        stack.appendChild(renderNode(vNode));
        estimatedNodeCenters[vNode.id] = cursorX + 6 + 64 + 18 + 32;
      }
      frame.appendChild(stack);
      track.appendChild(frame);

      cursorX += 156;
      track.appendChild(createWorkflowForwardArrowSvg());
      cursorX += 14;
    }

    // Terminal node
    track.appendChild(renderNode(graph.terminal));
    const estimatedTotalW = Math.max(320, cursorX + 70);
    canvas.appendChild(track);

    // Dedicated bounce-back SVG channel (rendered only when bounces exist)
    if (graph.bounces.length > 0) {
      const lane = el("div", "workflow-bounce-lane");
      const bounceSvg = createWorkflowSvgEl("svg", {
        class: "workflow-bounce-svg",
        height: "24",
        viewBox: `0 0 ${estimatedTotalW} 24`,
        "aria-hidden": "true",
        focusable: "false",
      });
      for (const bounce of graph.bounces) {
        const x1 = estimatedNodeCenters[bounce.fromNodeId] || 180;
        const x2 = estimatedNodeCenters[bounce.toNodeId] || x1 + 80;
        const geom = buildWorkflowBounceGeometry(x1, x2);
        const grp = createWorkflowSvgEl("g", {
          class: "workflow-bounce-group",
          "data-bounce-id": bounce.id,
          "data-from-cycle": String(bounce.fromCycle),
          "data-to-cycle": String(bounce.toCycle),
          "data-from-node": bounce.fromNodeId,
          "data-to-node": bounce.toNodeId,
        });
        grp.appendChild(
          createWorkflowSvgEl("path", {
            class: "workflow-bounce-path",
            d: geom.d,
          })
        );
        grp.appendChild(
          createWorkflowSvgEl("polygon", {
            class: "workflow-bounce-head",
            points: geom.headPoints,
          })
        );
        const labelEl = createWorkflowSvgEl("text", {
          class: "workflow-bounce-label",
          x: geom.labelX,
          y: "22",
        });
        labelEl.textContent = bounce.shortLabel;
        grp.appendChild(labelEl);
        bounceSvg.appendChild(grp);
      }
      lane.appendChild(bounceSvg);
      canvas.appendChild(lane);
    }

    rail.appendChild(canvas);
    swapChildren(graphEl, header, rail);
    graphEl.setAttribute("data-render-fingerprint", nextFingerprint);
    graphEl.setAttribute("data-rendered-ticket-id", ticketIdKey);
    graphEl.setAttribute("data-bounce-aligned", graph.bounces.length > 0 ? "0" : "1");

    if (isSameTicket && prevRailScrollLeft > 0) {
      rail.scrollLeft = prevRailScrollLeft;
    } else if (!isSameTicket) {
      rail.scrollLeft = 0;
    }

    if (graph.bounces.length > 0) {
      scheduleWorkflowBounceAlignment(graphEl);
    }
  }

  function renderBossCrewStepper(ticketRun, detailOverride) {
    if (!els.bossCrewStepper || !els.bossCrewStepperList) {
      return;
    }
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

    const resolvedDetail =
      detailOverride !== undefined
        ? detailOverride
        : state.bossWorkflowActiveDetail !== undefined
          ? state.bossWorkflowActiveDetail
          : state.selectedBossTicketDetail;

    const clearWorkflowGraph = () => {
      const graphEl = els.bossWorkflowGraph || document.getElementById("boss-workflow-graph");
      if (graphEl) {
        swapChildren(graphEl);
        graphEl.classList.add("hidden");
        if (typeof graphEl.removeAttribute === "function") {
          graphEl.removeAttribute("data-render-fingerprint");
          graphEl.removeAttribute("data-rendered-ticket-id");
          graphEl.removeAttribute("data-bounce-aligned");
        }
      }
    };

    const researchMode = Boolean(
      (ticketRun && isResearchRun(ticketRun)) ||
        (resolvedDetail && isResearchProject(resolvedDetail.project))
    );

    const populateLegacyStepperList = (run, isResearch, isHiddenCompat) => {
      if (!run) {
        swapChildren(els.bossCrewStepperList);
        els.bossCrewStepperList.classList.remove("is-research");
        return;
      }
      els.bossCrewStepperList.classList.toggle("is-research", isResearch);
      const steps = computeCrewPipelineSteps(run);
      const stepFrag =
        typeof document.createDocumentFragment === "function"
          ? document.createDocumentFragment()
          : null;
      const stepNodes = [];
      for (const step of steps) {
        const li = el("li", `crew-step is-${step.state}`);
        li.setAttribute("data-step", step.key);
        li.setAttribute("data-state", step.state);
        li.setAttribute("aria-label", `${step.title}: ${step.state} (${step.sub})`);
        if (!isHiddenCompat && step.state === "active") {
          li.setAttribute("aria-current", "step");
        }
        if (!isHiddenCompat) {
          const tooltip = formatStageTooltip(step.entries);
          if (tooltip) {
            setCustomTooltip(li, tooltip, `${step.title}: ${step.state} (${step.sub})`);
            li.tabIndex = 0;
          } else {
            setCustomTooltip(li, "");
          }
        }

        const head = el("div", "crew-step-head");
        const glyph = el("span", "crew-step-glyph", STEPPER_STATE_GLYPHS[step.state] || "○");
        glyph.setAttribute("aria-hidden", "true");
        head.appendChild(glyph);
        head.appendChild(el("span", "crew-step-title", step.title));
        li.appendChild(head);
        li.appendChild(el("span", "crew-step-sub mono", step.sub));

        if (stepFrag) {
          stepFrag.appendChild(li);
        } else {
          stepNodes.push(li);
        }
      }
      if (stepFrag) {
        swapChildren(els.bossCrewStepperList, stepFrag);
      } else {
        swapChildren(els.bossCrewStepperList, ...stepNodes);
      }
    };

    if (!researchMode) {
      const graph = deriveBossWorkflowGraph(resolvedDetail, ticketRun);
      if (!graph) {
        swapChildren(els.bossCrewStepperList);
        els.bossCrewStepperList.classList.remove("is-research");
        els.bossCrewStepperList.classList.remove("hidden");
        if (typeof els.bossCrewStepperList.removeAttribute === "function") {
          els.bossCrewStepperList.removeAttribute("aria-hidden");
        }
        clearWorkflowGraph();
        els.bossCrewStepper.classList.remove("is-workflow-graph");
        els.bossCrewStepper.classList.add("hidden");
        return;
      }
      populateLegacyStepperList(ticketRun, false, true);
      els.bossCrewStepperList.classList.add("hidden");
      els.bossCrewStepperList.setAttribute("aria-hidden", "true");
      els.bossCrewStepper.classList.remove("hidden");
      els.bossCrewStepper.classList.add("is-workflow-graph");
      renderBossWorkflowGraph(graph, resolvedDetail);
      return;
    }

    clearWorkflowGraph();
    els.bossCrewStepper.classList.remove("is-workflow-graph");
    if (!ticketRun) {
      swapChildren(els.bossCrewStepperList);
      els.bossCrewStepper.classList.add("hidden");
      els.bossCrewStepperList.classList.remove("is-research");
      els.bossCrewStepperList.classList.remove("hidden");
      if (typeof els.bossCrewStepperList.removeAttribute === "function") {
        els.bossCrewStepperList.removeAttribute("aria-hidden");
      }
      return;
    }

    els.bossCrewStepper.classList.remove("hidden");
    els.bossCrewStepperList.classList.remove("hidden");
    if (typeof els.bossCrewStepperList.removeAttribute === "function") {
      els.bossCrewStepperList.removeAttribute("aria-hidden");
    }
    populateLegacyStepperList(ticketRun, true, false);
  }

  const BOSS_FRICTION_CLAMP_CHARS = 150;
  const BOSS_FRICTION_CLAMP_LINES = 2;
  const BOSS_SPOTLIGHT_HIGHLIGHT_MS = 2600;
  const BOSS_SPOTLIGHT_HEADLINE_MAX_CHARS = 85;
  const MAX_FRICTION_FALLBACK_CHARS = 1000;
  const REOPEN_STATUS_CHANGE_RE =
    /\bfrom\s+`?done`?\s+to\s+`?(?:open|in[_ ]progress)`?\b|\b`?done`?\s*(?:->|→)\s*`?(?:open|in[_ ]progress)`?\b/i;
  const REPORT_VERDICT_LINE_RE =
    /^(?:overall\s+|final\s+)?verdict\s*:\s*(?:(?:overall\s+|final\s+)?verdict\s*:\s*)?(pass|fail)\b/i;
  const REPORT_VERDICT_TABLE_RE = /^\|\s*(?:overall\s+|final\s+)?verdict\s*\|\s*(pass|fail)\b/i;
  const REPORT_VERDICT_HEADING_ONLY_RE = /^(?:overall\s+|final\s+)?verdict\s*:?$/i;
  const REPORT_CYCLE_FIELD_RE = /^(?:[-*+]\s+)?cycle\s*:\s*(?:cycle\s+)?(\d+)\b/i;
  const REPORT_CYCLE_HEADING_RE = /\b(?:cycle\s+|c)(\d+)\b/i;
  const SPOTLIGHT_NON_BLOCKING_RE =
    /\b(?:non[- ]?blocking|optional|advisory|nice[- ]?to[- ]?have|nit(?:pick)?s?)\b/i;
  const SPOTLIGHT_DEFECT_HEADING_RE =
    /^(?:(?:UI-)?DEF-\d+|UI-\d+|Defect(?:\s+#?\d+|\s*\([^)]*\)|\s*[:—–-])|Probe\s+\d+[^\n]*\b(?:DEFECT|FAIL(?:ED)?)\b)/i;
  const SPOTLIGHT_DEFECT_LIST_RE =
    /^(?:(?:UI-)?DEF-\d+|UI-\d+|Defect(?:\s+#?\d+|\s*\([^)]*\)|\s*[:—–-])|Blocker(?:\s+#?\d+|\s*\([^)]*\)|\s*[:—–-])|Probe\s+\d+[^\n]*\b(?:DEFECT|FAIL(?:ED)?)\b)/i;
  const SPOTLIGHT_FAILING_AC_LIST_RE = /^(?:AC|DES)-\d+\b[^\n]*?\bFAIL\b/i;
  const SPOTLIGHT_SEVERITY_PAREN_RE =
    /\s*\((?:blocking|blocker|critical|high|medium|major|severity\s*:[^)]*|fail(?:ed)?|defect)(?:\s*[—–-]\s*[^)]*)?\)/gi;
  const MERGE_CONFLICT_COMMENT_RE =
    /merge\s+conflict|non-tiny\s+merge\s+conflict|post-rebase\s+check\s+failed|git\s+rebase\s+--abort/i;
  const MERGE_CONFLICT_BOILERPLATE_RE =
    /\bmain\b[^\n]*\buntouched\b|\breopen\s+the\s+ticket\b|\bgit\s+rebase\s+--abort\b/i;
  const MERGE_CONFLICT_HEADING_RE = /^merge\s+conflict\s+needs\s+your\s+review\b.*:?$/i;
  const OPAQUE_MERGE_CONFLICT_SUMMARY_RE = /^Aborted:\s*MERGE-CONFLICT\b/i;
  const MERGE_CONFLICT_DEFAULT_FALLBACK =
    "Merge conflict while rebasing onto main — review branch and ticket comments before rerunning.";
  const FRICTION_TECH_TOKEN_RE =
    /uv run (?:pytest|ruff format --check|ruff format|ruff check|ruff|[A-Za-z0-9_.-]+)|\bgit\s+(?:rebase|merge|checkout|cherry-pick|reset|status)(?:\s+--?[A-Za-z0-9-]+)*|Cache-Control:\s*no-cache|\b(?:feat|fix|task|chore|bugfix|hotfix|refactor)\/[A-Za-z0-9_.-]+|\b[A-Z][A-Z0-9_]{2,}=\/[A-Za-z0-9_./:-]+|\/(?:api|static|home|tmp|var|etc|usr|opt)\/[A-Za-z0-9_./?=&%:-]+|(?:\.agent-board|src|tests|docs|scripts)\/[A-Za-z0-9_./-]+|\b[A-Za-z0-9_][A-Za-z0-9_.-]*\.(?:py|js|mjs|cjs|ts|tsx|jsx|html|css|scss|json|jsonl|toml|yaml|yml|md|sh|sql|txt|cfg|ini|lock)\b|\bTKT-\d+\b|\b(?=[0-9a-f]{7}\b)(?=[0-9a-f]*[0-9])(?=[0-9a-f]*[a-f])[0-9a-f]{7}\b/g;

  function appendFrictionTokenChips(fragment, plainSegment) {
    if (!plainSegment) {
      return;
    }
    FRICTION_TECH_TOKEN_RE.lastIndex = 0;
    let lastIdx = 0;
    let match = FRICTION_TECH_TOKEN_RE.exec(plainSegment);
    while (match !== null) {
      const startIdx = match.index;
      const rawMatch = match[0];
      if (startIdx > lastIdx) {
        fragment.appendChild(document.createTextNode(plainSegment.slice(lastIdx, startIdx)));
      }
      let tokenText = rawMatch;
      let trailingDots = "";
      while (tokenText.endsWith(".")) {
        trailingDots += ".";
        tokenText = tokenText.slice(0, -1);
      }
      if (tokenText) {
        const prevChar = startIdx > 0 ? plainSegment[startIdx - 1] : "";
        if (RUN_NOTE_TICKET_RE.test(tokenText)) {
          fragment.appendChild(el("code", "note-token note-token-ticket", tokenText));
        } else if (RUN_NOTE_SHA_RE.test(tokenText)) {
          const isBlockedSha =
            prevChar === "#" || prevChar === "/" || prevChar === "-" || prevChar === "_";
          if (isBlockedSha) {
            fragment.appendChild(document.createTextNode(tokenText));
          } else {
            fragment.appendChild(el("code", "note-token note-token-sha", tokenText));
          }
        } else {
          fragment.appendChild(el("code", "md-inline-code", tokenText));
        }
      }
      if (trailingDots) {
        fragment.appendChild(document.createTextNode(trailingDots));
      }
      lastIdx = startIdx + rawMatch.length;
      match = FRICTION_TECH_TOKEN_RE.exec(plainSegment);
    }
    if (lastIdx < plainSegment.length) {
      fragment.appendChild(document.createTextNode(plainSegment.slice(lastIdx)));
    }
  }

  function renderBossFrictionTokens(text) {
    const fragment = document.createDocumentFragment();
    if (!text) {
      return fragment;
    }
    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    let plainStart = 0;
    let i = 0;

    while (i < text.length) {
      if (text[i] === "`") {
        let runEnd = i + 1;
        while (runEnd < text.length && text[runEnd] === "`") {
          runEnd += 1;
        }
        const tickLen = runEnd - i;
        const closePos = findNextBacktickRun(runsByLen, tickLen, runEnd);
        if (closePos !== -1) {
          if (i > plainStart) {
            appendFrictionTokenChips(fragment, text.slice(plainStart, i));
          }
          let codeText = text.slice(runEnd, closePos);
          if (
            codeText.length >= 2 &&
            codeText.startsWith(" ") &&
            codeText.endsWith(" ") &&
            codeText.trim().length > 0
          ) {
            codeText = codeText.slice(1, -1);
          }
          fragment.appendChild(el("code", "md-inline-code", codeText));
          i = closePos + tickLen;
          plainStart = i;
          continue;
        }
        i = runEnd;
        continue;
      }
      i += 1;
    }

    if (plainStart < text.length) {
      appendFrictionTokenChips(fragment, text.slice(plainStart));
    }
    return fragment;
  }

  function cleanMergeConflictCommentLine(rawLine) {
    let line = String(rawLine || "").trim();
    if (!line) {
      return "";
    }
    line = line
      .replace(/^#{1,6}\s+/, "")
      .replace(/^>\s*/, "")
      .replace(/^(?:[-*+]|\d+\.)\s+/, "")
      .trim();
    line = line
      .replace(/\*\*([^*]+)\*\*/g, "$1")
      .replace(/^\*\*|\*\*$/g, "")
      .replace(/\s+/g, " ")
      .trim();
    return line;
  }

  function extractMergeConflictFallbackFromContext(detail) {
    if (!detail || !Array.isArray(detail.context) || detail.context.length === 0) {
      return "";
    }
    for (let idx = detail.context.length - 1; idx >= 0; idx -= 1) {
      const entry = detail.context[idx];
      if (!entry || typeof entry !== "object") {
        continue;
      }
      const role = String(entry.role || "").trim().toLowerCase();
      const kind = String(entry.kind || "").trim().toLowerCase();
      if (role !== "boss" || kind !== "comment") {
        continue;
      }
      const content = typeof entry.content === "string" ? entry.content : "";
      if (!content || !MERGE_CONFLICT_COMMENT_RE.test(content)) {
        continue;
      }

      const lines = content.replace(/\r\n?/g, "\n").split("\n");
      const substantiveLines = [];
      let fallbackHeading = "";
      for (const rawLine of lines) {
        const cleaned = cleanMergeConflictCommentLine(rawLine);
        if (!cleaned) {
          continue;
        }
        if (MERGE_CONFLICT_BOILERPLATE_RE.test(cleaned)) {
          continue;
        }
        if (MERGE_CONFLICT_HEADING_RE.test(cleaned)) {
          if (!fallbackHeading) {
            fallbackHeading = cleaned.replace(/:+$/, "").trim();
          }
          continue;
        }
        substantiveLines.push(cleaned);
      }

      let extracted =
        substantiveLines.length > 0 ? substantiveLines.join(" ") : fallbackHeading;
      extracted = extracted.replace(/\s+/g, " ").trim();
      if (!extracted) {
        continue;
      }
      if (extracted.length > MAX_FRICTION_FALLBACK_CHARS) {
        extracted = `${extracted.slice(0, MAX_FRICTION_FALLBACK_CHARS - 1).trimEnd()}…`;
      }
      return extracted;
    }
    return "";
  }

  function getBossContextEntryKey(detailId, entry, contextIdx) {
    const entryIdPart =
      entry && entry.id !== null && entry.id !== undefined ? entry.id : contextIdx;
    const createdPart = entry && entry.created_at ? entry.created_at : "";
    return `ticket-msg|${detailId}|${entryIdPart}|${createdPart}`;
  }

  function stripMarkdownBoldMarkers(text) {
    return String(text || "")
      .replace(/\*\*([^*]+)\*\*/g, "$1")
      .replace(/^\*\*|\*\*$/g, "");
  }

  function getCurrentRunContextEntries(detail) {
    if (!detail || !Array.isArray(detail.context) || detail.context.length === 0) {
      return [];
    }
    let reopenBoundaryIdx = -1;
    for (let idx = detail.context.length - 1; idx >= 0; idx -= 1) {
      const entry = detail.context[idx];
      if (!entry || typeof entry !== "object") {
        continue;
      }
      const kind = String(entry.kind || "").trim().toLowerCase();
      if (kind !== "status_change") {
        continue;
      }
      const content = typeof entry.content === "string" ? entry.content : "";
      if (REOPEN_STATUS_CHANGE_RE.test(content)) {
        reopenBoundaryIdx = idx;
        break;
      }
    }
    const scoped = [];
    for (let idx = reopenBoundaryIdx + 1; idx < detail.context.length; idx += 1) {
      const entry = detail.context[idx];
      if (entry && typeof entry === "object") {
        scoped.push({ entry, contextIndex: idx });
      }
    }
    return scoped;
  }

  function parseReportVerdict(content) {
    if (typeof content !== "string" || !content.trim()) {
      return null;
    }
    const lines = content.replace(/\r\n?/g, "\n").split("\n");
    let inCodeFence = false;
    let expectVerdictNextLine = false;
    let tableVerdict = null;

    for (const rawLine of lines) {
      const trimmed = rawLine.trim();
      if (/^(?:`{3,}|~{3,})/.test(trimmed)) {
        inCodeFence = !inCodeFence;
        continue;
      }
      if (inCodeFence || !trimmed) {
        continue;
      }

      const normalizedForVerdict = trimmed
        .replace(/^#{1,6}\s+/, "")
        .replace(/^>\s*/, "")
        .replace(/^(?:[-*+]|\d+\.)\s+/, "")
        .replace(/[*_`]/g, "")
        .replace(/\s+/g, " ")
        .trim();

      if (expectVerdictNextLine) {
        expectVerdictNextLine = false;
        const nextMatch = /^(?:verdict\s*:\s*)?(pass|fail)\b/i.exec(normalizedForVerdict);
        if (nextMatch) {
          return nextMatch[1].toLowerCase();
        }
      }

      const lineMatch = REPORT_VERDICT_LINE_RE.exec(normalizedForVerdict);
      if (lineMatch) {
        return lineMatch[1].toLowerCase();
      }

      if (REPORT_VERDICT_HEADING_ONLY_RE.test(normalizedForVerdict)) {
        expectVerdictNextLine = true;
        continue;
      }

      if (tableVerdict === null && trimmed.startsWith("|")) {
        const cleanedTableLine = trimmed.replace(/[*_`]/g, "");
        const tableMatch = REPORT_VERDICT_TABLE_RE.exec(cleanedTableLine);
        if (tableMatch) {
          tableVerdict = tableMatch[1].toLowerCase();
        }
      }
    }
    return tableVerdict;
  }

  function parseReportCycleNumber(content) {
    if (typeof content !== "string" || !content.trim()) {
      return null;
    }
    const lines = content.replace(/\r\n?/g, "\n").split("\n");
    let inCodeFence = false;
    let inspectedLines = 0;

    for (const rawLine of lines) {
      const trimmed = rawLine.trim();
      if (/^(?:`{3,}|~{3,})/.test(trimmed)) {
        inCodeFence = !inCodeFence;
        continue;
      }
      if (inCodeFence || !trimmed) {
        continue;
      }
      inspectedLines += 1;
      if (inspectedLines > 15) {
        break;
      }
      const noBold = stripMarkdownBoldMarkers(trimmed).replace(/[*`]/g, "").trim();
      const fieldMatch = REPORT_CYCLE_FIELD_RE.exec(noBold);
      if (fieldMatch) {
        const parsed = Number.parseInt(fieldMatch[1], 10);
        if (Number.isInteger(parsed) && parsed >= 1) {
          return parsed;
        }
      }
      if (inspectedLines <= 5 && /^#{1,3}\s+/.test(trimmed)) {
        const headingText = noBold.replace(/^#{1,3}\s+/, "").trim();
        const headingMatch = REPORT_CYCLE_HEADING_RE.exec(headingText);
        if (headingMatch) {
          const parsed = Number.parseInt(headingMatch[1], 10);
          if (Number.isInteger(parsed) && parsed >= 1) {
            return parsed;
          }
        }
      }
    }
    return null;
  }

  function truncateSpotlightHeadline(text, maxChars = BOSS_SPOTLIGHT_HEADLINE_MAX_CHARS) {
    const clean = String(text || "").replace(/\s+/g, " ").trim();
    if (!clean || clean.length <= maxChars) {
      return clean;
    }
    let slice = clean.slice(0, maxChars - 1);
    const lastSpace = slice.lastIndexOf(" ");
    if (lastSpace >= Math.floor(maxChars * 0.55)) {
      slice = slice.slice(0, lastSpace);
    }
    slice = slice.replace(/[,;:\-—–(\s]+$/, "").trimEnd();
    const tickCount = (slice.match(/`/g) || []).length;
    if (tickCount % 2 === 1) {
      const lastTick = slice.lastIndexOf("`");
      if (lastTick > 0) {
        const beforeTick = slice.slice(0, lastTick).replace(/[,;:\-—–(\s]+$/, "").trimEnd();
        if (beforeTick.length >= Math.floor(maxChars * 0.4)) {
          slice = beforeTick;
        } else {
          slice = slice.replace(/`([^`]*)$/, "$1").trimEnd();
        }
      }
    }
    return `${slice}…`;
  }

  function cleanSpotlightHeadline(rawLine) {
    let line = String(rawLine || "").trim();
    if (!line) {
      return "";
    }
    line = line
      .replace(/^#{1,6}\s+/, "")
      .replace(/^>\s*/, "")
      .replace(/^(?:[-*+]|\d+\.)\s+/, "")
      .trim();
    line = stripMarkdownBoldMarkers(line);
    line = line.replace(SPOTLIGHT_SEVERITY_PAREN_RE, "");
    line = line
      .replace(/\s*:\s*:/g, ":")
      .replace(/\s+:/g, ":")
      .replace(/^[:—–-]+\s*/, "")
      .replace(/\s+/g, " ")
      .trim();
    return truncateSpotlightHeadline(line, BOSS_SPOTLIGHT_HEADLINE_MAX_CHARS);
  }

  function extractTopDefectHeadline(content) {
    if (typeof content !== "string" || !content.trim()) {
      return "";
    }
    const lines = content.replace(/\r\n?/g, "\n").split("\n");
    let inCodeFence = false;
    let nonBlockingHeadingLevel = null;
    let tier1 = "";
    let tier2 = "";
    let tier3 = "";

    for (const rawLine of lines) {
      const trimmed = rawLine.trim();
      if (/^(?:`{3,}|~{3,})/.test(trimmed)) {
        inCodeFence = !inCodeFence;
        continue;
      }
      if (inCodeFence || !trimmed) {
        continue;
      }

      const headingMatch = /^(#{1,6})\s+(.+)$/.exec(trimmed);
      if (headingMatch) {
        const level = headingMatch[1].length;
        const headingBody = stripMarkdownBoldMarkers(headingMatch[2].trim())
          .replace(/^\d+\.\s+/, "")
          .trim();
        const isNonBlockingHeading = SPOTLIGHT_NON_BLOCKING_RE.test(headingBody);

        if (nonBlockingHeadingLevel !== null && level <= nonBlockingHeadingLevel) {
          nonBlockingHeadingLevel = null;
        }
        if (isNonBlockingHeading) {
          if (nonBlockingHeadingLevel === null || level < nonBlockingHeadingLevel) {
            nonBlockingHeadingLevel = level;
          }
          continue;
        }
        if (nonBlockingHeadingLevel !== null) {
          continue;
        }

        if (!tier1 && level >= 2 && SPOTLIGHT_DEFECT_HEADING_RE.test(headingBody)) {
          const cleaned = cleanSpotlightHeadline(headingBody);
          if (cleaned) {
            tier1 = cleaned;
            break;
          }
        }
        continue;
      }

      if (nonBlockingHeadingLevel !== null) {
        continue;
      }

      const listMatch = /^(?:[-*+]|\d+\.)\s+(.+)$/.exec(trimmed);
      if (listMatch) {
        const itemBody = stripMarkdownBoldMarkers(listMatch[1].trim()).trim();
        if (SPOTLIGHT_NON_BLOCKING_RE.test(itemBody)) {
          continue;
        }
        if (!tier2 && SPOTLIGHT_DEFECT_LIST_RE.test(itemBody)) {
          const cleaned = cleanSpotlightHeadline(itemBody);
          if (cleaned) {
            tier2 = cleaned;
          }
          continue;
        }
        if (!tier3 && SPOTLIGHT_FAILING_AC_LIST_RE.test(itemBody)) {
          const passIdx = itemBody.search(/\bPASS\b/i);
          const failIdx = itemBody.search(/\bFAIL\b/i);
          if (passIdx === -1 || failIdx < passIdx) {
            const cleaned = cleanSpotlightHeadline(itemBody);
            if (cleaned) {
              tier3 = cleaned;
            }
          }
        }
        continue;
      }

      if (!tier3 && trimmed.startsWith("|") && trimmed.endsWith("|")) {
        const rawCells = trimmed
          .slice(1, -1)
          .split("|")
          .map((cell) => stripMarkdownBoldMarkers(cell.trim()).trim());
        if (
          rawCells.length >= 2 &&
          !rawCells.every((cell) => /^:?-{2,}:?$/.test(cell)) &&
          !SPOTLIGHT_NON_BLOCKING_RE.test(rawCells.join(" "))
        ) {
          const failCellIdx = rawCells.findIndex((cell, idx) => idx > 0 && /^FAIL\b/i.test(cell));
          const hasEarlierPass =
            failCellIdx > 1 &&
            rawCells.slice(1, failCellIdx).some((cell) => /^PASS\b/i.test(cell));
          const subjectCell = rawCells[0];
          if (
            failCellIdx !== -1 &&
            !hasEarlierPass &&
            subjectCell &&
            !/^(?:ac|criterion|check|probe|item|id|gate|requirement)$/i.test(subjectCell)
          ) {
            const failRest = rawCells[failCellIdx]
              .replace(/^FAIL\b(?:\s*[:—–-]\s*)?/i, "")
              .replace(/^\((.+)\)$/, "$1")
              .trim();
            const extraNotes = rawCells
              .slice(failCellIdx + 1)
              .filter((cell) => cell && cell !== "—" && cell !== "-")
              .join(" — ");
            const detailPart = extraNotes || failRest;
            const candidate = detailPart ? `${subjectCell}: ${detailPart}` : `${subjectCell}: FAIL`;
            const cleaned = cleanSpotlightHeadline(candidate);
            if (cleaned) {
              tier3 = cleaned;
            }
          }
        }
      }
    }

    return tier1 || tier2 || tier3 || "";
  }

  function findLatestScopedReports(scopedEntries, skipUi) {
    let latestQa = null;
    let latestUi = null;

    for (let i = scopedEntries.length - 1; i >= 0; i -= 1) {
      const item = scopedEntries[i];
      const kind = String(item.entry.kind || "").trim().toLowerCase();
      if (!latestQa && kind === "qa_report") {
        const content = typeof item.entry.content === "string" ? item.entry.content : "";
        latestQa = {
          gate: "qa",
          entry: item.entry,
          contextIndex: item.contextIndex,
          verdict: parseReportVerdict(content),
          cycle: parseReportCycleNumber(content),
        };
      } else if (!skipUi && !latestUi && kind === "ui_grade") {
        const content = typeof item.entry.content === "string" ? item.entry.content : "";
        latestUi = {
          gate: "ui",
          entry: item.entry,
          contextIndex: item.contextIndex,
          verdict: parseReportVerdict(content),
          cycle: parseReportCycleNumber(content),
        };
      }
      if (latestQa && (skipUi || latestUi)) {
        break;
      }
    }
    return { latestQa, latestUi };
  }

  function shouldDismissFixLoopSpotlight(ticketRun, detail, currentCycle, latestReports) {
    const detailStatus = String((detail && detail.status) || "").trim().toLowerCase();
    if (detailStatus === "done") {
      return true;
    }
    if (!ticketRun || ticketRun.status === "succeeded") {
      return true;
    }

    const stageUpper = String(ticketRun.current_stage || "").trim().toUpperCase();
    if (stageUpper === "BOSS-SHIP" || stageUpper === "DONE") {
      return true;
    }

    if (
      Array.isArray(ticketRun.active_roles) &&
      ticketRun.active_roles.some((role) => String(role || "").trim().toLowerCase() === "boss")
    ) {
      return true;
    }

    const verifyStepsForCycle = Array.isArray(ticketRun.stage_history)
      ? ticketRun.stage_history.filter(
          (step) =>
            step &&
            String(step.step || "").trim().toLowerCase() === "verify" &&
            Number(step.cycle) === currentCycle
        )
      : [];
    if (
      verifyStepsForCycle.length > 0 &&
      verifyStepsForCycle.every((step) => {
        const stepStatus = String(step.status || "").trim().toLowerCase();
        const stepVerdict = String(step.verdict || "").trim().toLowerCase();
        return stepStatus === "passed" && stepVerdict !== "fail";
      })
    ) {
      return true;
    }

    const skipUi = ticketRun.skip_ui === true;
    const qaPassedCurrent = Boolean(
      latestReports.latestQa &&
        latestReports.latestQa.verdict === "pass" &&
        latestReports.latestQa.cycle === currentCycle
    );
    const uiPassedCurrent = Boolean(
      latestReports.latestUi &&
        latestReports.latestUi.verdict === "pass" &&
        latestReports.latestUi.cycle === currentCycle
    );
    if (skipUi && qaPassedCurrent) {
      return true;
    }
    if (!skipUi && qaPassedCurrent && uiPassedCurrent) {
      return true;
    }

    return false;
  }

  function buildBossFixLoopSpotlight(ticketRun, detail) {
    if (
      !ticketRun ||
      ticketRun.status !== "running" ||
      !Number.isInteger(ticketRun.current_cycle) ||
      ticketRun.current_cycle < 2
    ) {
      return null;
    }

    const currentCycle = ticketRun.current_cycle;
    const prevCycle = currentCycle - 1;
    const skipUi = ticketRun.skip_ui === true;
    const scopedEntries = getCurrentRunContextEntries(detail);
    const latestReports = findLatestScopedReports(scopedEntries, skipUi);

    if (shouldDismissFixLoopSpotlight(ticketRun, detail, currentCycle, latestReports)) {
      return null;
    }

    const qaFailed = Boolean(latestReports.latestQa && latestReports.latestQa.verdict === "fail");
    const qaPassed = Boolean(latestReports.latestQa && latestReports.latestQa.verdict === "pass");
    const uiFailed = Boolean(
      !skipUi && latestReports.latestUi && latestReports.latestUi.verdict === "fail"
    );
    const uiPassed = Boolean(
      !skipUi && latestReports.latestUi && latestReports.latestUi.verdict === "pass"
    );

    const qaHeadline = qaFailed ? extractTopDefectHeadline(latestReports.latestQa.entry.content) : "";
    const uiHeadline = uiFailed ? extractTopDefectHeadline(latestReports.latestUi.entry.content) : "";

    let summary = `Looping to Cycle ${currentCycle} after Cycle ${prevCycle} review`;
    if (qaFailed && uiFailed) {
      if (qaHeadline && uiHeadline) {
        summary = `QA C${prevCycle} Fail: ${qaHeadline} · UI Grader C${prevCycle} Fail: ${uiHeadline}`;
      } else if (qaHeadline) {
        summary = `QA C${prevCycle} Fail: ${qaHeadline} · UI Grader C${prevCycle}: Fail`;
      } else if (uiHeadline) {
        summary = `UI Grader C${prevCycle} Fail: ${uiHeadline} · QA C${prevCycle}: Fail`;
      }
    } else if (qaFailed && qaHeadline) {
      summary = uiPassed
        ? `QA C${prevCycle} Fail: ${qaHeadline} · UI Grader C${prevCycle}: Pass`
        : `QA C${prevCycle} Fail: ${qaHeadline}`;
    } else if (uiFailed && uiHeadline) {
      summary = qaPassed
        ? `UI Grader C${prevCycle} Fail: ${uiHeadline} · QA C${prevCycle}: Pass`
        : `UI Grader C${prevCycle} Fail: ${uiHeadline}`;
    }

    const jumpTargets = [];
    if (qaFailed && uiFailed) {
      jumpTargets.push({
        label: "View QA Report",
        ariaLabel: `View Cycle ${prevCycle} QA Report in Full Timeline`,
        gate: "qa",
        entryMeta: latestReports.latestQa,
      });
      jumpTargets.push({
        label: "View UI Grade",
        ariaLabel: `View Cycle ${prevCycle} UI Grade in Full Timeline`,
        gate: "ui",
        entryMeta: latestReports.latestUi,
      });
    } else if (qaFailed) {
      jumpTargets.push({
        label: `View C${prevCycle} Report`,
        ariaLabel: `View Cycle ${prevCycle} QA Report in Full Timeline`,
        gate: "qa",
        entryMeta: latestReports.latestQa,
      });
    } else if (uiFailed) {
      jumpTargets.push({
        label: `View C${prevCycle} Report`,
        ariaLabel: `View Cycle ${prevCycle} UI Grade in Full Timeline`,
        gate: "ui",
        entryMeta: latestReports.latestUi,
      });
    }

    return {
      currentCycle,
      prevCycle,
      label: `Fix Cycle ${currentCycle}`,
      summary,
      jumpTargets,
    };
  }

  function clearBossSpotlightHighlight() {
    if (state.bossSpotlightHighlightTimerId !== null) {
      clearTimeout(state.bossSpotlightHighlightTimerId);
      state.bossSpotlightHighlightTimerId = null;
    }
    state.bossSpotlightHighlightKey = null;
    state.bossSpotlightHighlightTicketId = null;
    if (els.bossDialogueThread && els.bossDialogueThread.children) {
      for (const child of Array.from(els.bossDialogueThread.children)) {
        if (child && child.classList) {
          child.classList.remove("is-spotlight-target");
        }
      }
    }
  }

  function jumpToBossTimelineEntry(detail, entryMeta) {
    const activeDetail =
      state.selectedBossTicketDetail &&
      detail &&
      String(state.selectedBossTicketDetail.id) === String(detail.id)
        ? state.selectedBossTicketDetail
        : detail;
    if (!activeDetail || !entryMeta || !entryMeta.entry) {
      return;
    }

    const allEntries = Array.isArray(activeDetail.context) ? activeDetail.context : [];
    let targetIdx =
      Number.isInteger(entryMeta.contextIndex) &&
      entryMeta.contextIndex >= 0 &&
      entryMeta.contextIndex < allEntries.length
        ? entryMeta.contextIndex
        : -1;
    if (
      entryMeta.entry.id !== null &&
      entryMeta.entry.id !== undefined &&
      (targetIdx === -1 || !allEntries[targetIdx] || allEntries[targetIdx].id !== entryMeta.entry.id)
    ) {
      targetIdx = allEntries.findIndex((item) => item && item.id === entryMeta.entry.id);
    }
    if (targetIdx === -1) {
      return;
    }

    const targetEntry = allEntries[targetIdx];
    const targetKey = getBossContextEntryKey(activeDetail.id, targetEntry, targetIdx);

    state.bossDialogueMode = "all";
    if (
      allEntries.length > DEFAULT_BOSS_DIALOGUE_LIMIT &&
      targetIdx < allEntries.length - DEFAULT_BOSS_DIALOGUE_LIMIT
    ) {
      state.bossThreadExpanded[activeDetail.id] = true;
    }
    setNoteExpanded(targetKey, true);
    clearBossSpotlightHighlight();
    state.bossDialoguePendingScrollBehavior = { type: "spotlight" };
    renderBossTicketDetail(activeDetail);

    if (!els.bossDialogueThread || !els.bossDialogueThread.children) {
      return;
    }
    const targetLi = Array.from(els.bossDialogueThread.children).find(
      (node) =>
        node &&
        typeof node.getAttribute === "function" &&
        node.getAttribute("data-context-entry-key") === targetKey
    );
    if (!targetLi) {
      return;
    }

    if (typeof targetLi.scrollIntoView === "function") {
      targetLi.scrollIntoView({ behavior: getScrollBehavior(), block: "start" });
    }
    updateBossDialogueJumpLatest();
    if (typeof targetLi.querySelector === "function") {
      const targetBody = targetLi.querySelector(".boss-dialogue-msg-body");
      if (targetBody && targetBody.classList) {
        targetBody.classList.remove("md-clamped-msg");
      }
      const targetToggle = targetLi.querySelector(".btn-text-toggle");
      if (targetToggle) {
        targetToggle.textContent = "Show less";
        if (typeof targetToggle.setAttribute === "function") {
          targetToggle.setAttribute("aria-expanded", "true");
        }
      }
    }
    targetLi.classList.add("is-spotlight-target");
    state.bossSpotlightHighlightKey = targetKey;
    state.bossSpotlightHighlightTicketId = activeDetail.id;
    state.bossSpotlightHighlightTimerId = setTimeout(() => {
      clearBossSpotlightHighlight();
    }, BOSS_SPOTLIGHT_HIGHLIGHT_MS);
  }

  function clearFallbackFrictionToggles() {
    if (!els.bossCrewFriction || !els.bossCrewFriction.children) {
      return;
    }
    const children = Array.from(els.bossCrewFriction.children);
    for (const child of children) {
      if (
        child &&
        child.tagName === "BUTTON" &&
        child.classList &&
        (child.classList.contains("btn-text-toggle") ||
          child.classList.contains("crew-friction-jump-btn"))
      ) {
        els.bossCrewFriction.removeChild(child);
      }
    }
  }

  function renderBossCrewFriction(ticketRun, detail = null) {
    if (!els.bossCrewFriction || !els.bossCrewFrictionLabel || !els.bossCrewFrictionText) {
      return;
    }
    const actionsSlot =
      els.bossCrewFrictionActions || document.getElementById("boss-crew-friction-actions");
    const ctaSlot =
      els.bossCrewFrictionCta || document.getElementById("boss-crew-friction-cta");

    const clearCtaSlot = () => {
      if (ctaSlot) {
        clearNode(ctaSlot);
        ctaSlot.classList.add("hidden");
      }
    };

    const hideBanner = () => {
      els.bossCrewFriction.className = "crew-friction hidden";
      els.bossCrewFriction.setAttribute("role", "status");
      els.bossCrewFrictionLabel.textContent = "";
      clearNode(els.bossCrewFrictionText);
      els.bossCrewFrictionText.className = "crew-friction-text";
      if (actionsSlot) {
        clearNode(actionsSlot);
      } else {
        clearFallbackFrictionToggles();
      }
      clearCtaSlot();
    };

    const appendActionControl = (node) => {
      if (actionsSlot) {
        actionsSlot.appendChild(node);
      } else {
        els.bossCrewFriction.appendChild(node);
      }
    };

    const attachClampToggleIfNeeded = (displayText) => {
      const needsClamp = shouldClampText(
        displayText,
        BOSS_FRICTION_CLAMP_CHARS,
        BOSS_FRICTION_CLAMP_LINES
      );
      if (!needsClamp) {
        els.bossCrewFrictionText.className = "crew-friction-text";
        return;
      }
      const ticketKey =
        (ticketRun && ticketRun.ticket_key) ||
        (detail && detail.ticket_key) ||
        (detail && detail.id !== undefined && detail.id !== null ? String(detail.id) : "unknown");
      const expandKey = `boss-friction:${ticketKey}:${shortHash(displayText)}`;
      let isExpanded = state.expandedNotes.has(expandKey);

      const toggleBtn = el("button", "btn-text-toggle");
      toggleBtn.type = "button";
      toggleBtn.setAttribute("aria-controls", "boss-crew-friction-text");

      const applyClampState = () => {
        els.bossCrewFrictionText.className = isExpanded
          ? "crew-friction-text"
          : "crew-friction-text is-clamped-2";
        toggleBtn.textContent = isExpanded ? "Show less" : "Show more";
        toggleBtn.setAttribute("aria-expanded", String(isExpanded));
      };

      toggleBtn.addEventListener("click", () => {
        isExpanded = !isExpanded;
        setNoteExpanded(expandKey, isExpanded);
        applyClampState();
      });
      applyClampState();
      appendActionControl(toggleBtn);
    };

    if (!ticketRun) {
      hideBanner();
      return;
    }

    const isFailed = ticketRun.status === "failed";
    const detailStatus = String((detail && detail.status) || "").trim().toLowerCase();

    if (!isFailed) {
      if (detailStatus === "done" || ticketRun.status === "succeeded") {
        hideBanner();
        return;
      }

      if (ticketRun.status === "running" && Number.isInteger(ticketRun.current_cycle)) {
        if (ticketRun.current_cycle < 2) {
          hideBanner();
          return;
        }
        const spotlight = buildBossFixLoopSpotlight(ticketRun, detail);
        if (!spotlight) {
          hideBanner();
          return;
        }

        els.bossCrewFriction.className = "crew-friction is-warn is-fix-loop-spotlight";
        els.bossCrewFriction.setAttribute("role", "status");
        els.bossCrewFrictionLabel.textContent = spotlight.label;

        clearNode(els.bossCrewFrictionText);
        els.bossCrewFrictionText.appendChild(renderBossFrictionTokens(spotlight.summary));

        if (actionsSlot) {
          clearNode(actionsSlot);
        } else {
          clearFallbackFrictionToggles();
        }
        clearCtaSlot();

        attachClampToggleIfNeeded(spotlight.summary);

        for (const target of spotlight.jumpTargets) {
          const jumpBtn = el("button", "crew-friction-jump-btn", target.label);
          jumpBtn.type = "button";
          jumpBtn.setAttribute("aria-label", target.ariaLabel);
          jumpBtn.setAttribute("data-jump-gate", target.gate);
          jumpBtn.addEventListener("click", () => {
            jumpToBossTimelineEntry(detail, target.entryMeta);
          });
          appendActionControl(jumpBtn);
        }
        return;
      }
    }

    const detailTicketIdKey =
      detail && detail.id !== null && detail.id !== undefined ? String(detail.id) : "";
    const runFingerprint =
      isFailed && typeof buildCrewRunFingerprint === "function"
        ? buildCrewRunFingerprint(ticketRun)
        : "";
    const dismissedRuns =
      state && state.bossDismissedFrictionRuns ? state.bossDismissedFrictionRuns : null;
    if (
      isFailed &&
      detailTicketIdKey &&
      runFingerprint &&
      dismissedRuns &&
      dismissedRuns[detailTicketIdKey] === runFingerprint
    ) {
      hideBanner();
      return;
    }

    const isMergeConflictStage =
      isFailed &&
      String(ticketRun.current_stage || "").trim().toUpperCase() === "MERGE-CONFLICT";
    const failureReason =
      isFailed && typeof ticketRun.failure_reason === "string"
        ? ticketRun.failure_reason.trim()
        : "";
    const frictionSummary =
      typeof ticketRun.friction_summary === "string" ? ticketRun.friction_summary.trim() : "";

    let displayText = "";
    if (isFailed && failureReason) {
      displayText = failureReason;
    } else if (isMergeConflictStage) {
      const commentFallback = extractMergeConflictFallbackFromContext(detail);
      if (commentFallback) {
        displayText = commentFallback;
      } else if (frictionSummary && !OPAQUE_MERGE_CONFLICT_SUMMARY_RE.test(frictionSummary)) {
        displayText = frictionSummary;
      } else {
        displayText = MERGE_CONFLICT_DEFAULT_FALLBACK;
      }
    } else {
      displayText = frictionSummary;
    }

    if (!displayText) {
      hideBanner();
      return;
    }

    const isMergeConflict =
      isMergeConflictStage ||
      (isFailed && Boolean(failureReason) && /\bmerge\s+conflict\b/i.test(failureReason));
    const labelText = isMergeConflict
      ? "✕ Merge Conflict"
      : isFailed
        ? frictionSummary.startsWith("Escalated")
          ? "✕ Escalated"
          : "✕ Aborted"
        : "⚠ Fix Loop";

    els.bossCrewFriction.className = `crew-friction ${isFailed ? "is-danger" : "is-warn"}`;
    els.bossCrewFriction.setAttribute("role", isFailed ? "alert" : "status");
    els.bossCrewFrictionLabel.textContent = labelText;

    clearNode(els.bossCrewFrictionText);
    els.bossCrewFrictionText.appendChild(renderBossFrictionTokens(displayText));

    if (actionsSlot) {
      clearNode(actionsSlot);
    } else {
      clearFallbackFrictionToggles();
    }

    attachClampToggleIfNeeded(displayText);

    if (ctaSlot) {
      clearNode(ctaSlot);
      if (isFailed && detailStatus !== "done") {
        const isResearch =
          typeof isResearchProject === "function" &&
          isResearchProject((detail && detail.project) || (ticketRun && ticketRun.project) || "");
        const rerunLabel = isResearch ? "Rerun Research" : "Rerun Crew";
        const isLaunching = Boolean(
          detailTicketIdKey &&
            state &&
            state.bossLaunchingTicketIds &&
            state.bossLaunchingTicketIds.has(detailTicketIdKey)
        );
        const isReopening = Boolean(
          detailTicketIdKey &&
            state &&
            state.bossReopeningTicketIds &&
            state.bossReopeningTicketIds.has(detailTicketIdKey)
        );
        const isThisRunning = false;
        const liveRuns = typeof getLiveCrewRuns === "function" ? getLiveCrewRuns() : [];
        const maxSlots = typeof getMaxConcurrentCrews === "function" ? getMaxConcurrentCrews() : 2;
        const isAllSlotsBusy = !isThisRunning && !isLaunching && liveRuns.length >= maxSlots;
        const allBusyTip =
          isAllSlotsBusy && typeof formatAllCrewSlotsBusyTooltip === "function"
            ? formatAllCrewSlotsBusyTooltip(liveRuns, maxSlots)
            : "";

        const rerunBtn = el("button", "crew-friction-rerun-btn", rerunLabel);
        rerunBtn.type = "button";
        rerunBtn.id = "boss-crew-friction-rerun-btn";
        const rerunDisabled = Boolean(
          isLaunching || isThisRunning || isAllSlotsBusy || isReopening
        );
        rerunBtn.disabled = rerunDisabled;
        if (isLaunching) {
          rerunBtn.setAttribute("aria-busy", "true");
        }
        if (typeof setCustomTooltip === "function") {
          if (isAllSlotsBusy && allBusyTip) {
            setCustomTooltip(
              rerunBtn,
              allBusyTip,
              `${rerunLabel} — disabled because all crew slots are busy`
            );
          } else {
            setCustomTooltip(rerunBtn, "");
          }
        }
        rerunBtn.addEventListener("click", () => {
          if (typeof handleStartCrewClick === "function") {
            void handleStartCrewClick();
          }
        });

        const dismissBtn = el("button", "crew-friction-dismiss-btn", "Dismiss");
        dismissBtn.type = "button";
        dismissBtn.id = "boss-crew-friction-dismiss-btn";
        dismissBtn.setAttribute("aria-label", "Dismiss failure banner for this run");
        dismissBtn.addEventListener("click", () => {
          if (detailTicketIdKey && runFingerprint && dismissedRuns) {
            dismissedRuns[detailTicketIdKey] = runFingerprint;
          }
          if (typeof hideDarkTooltip === "function") {
            hideDarkTooltip();
          }
          hideBanner();
          if (
            els.bossStartCrewBtn &&
            !els.bossStartCrewBtn.disabled &&
            typeof els.bossStartCrewBtn.focus === "function"
          ) {
            els.bossStartCrewBtn.focus();
          }
        });

        ctaSlot.appendChild(rerunBtn);
        ctaSlot.appendChild(dismissBtn);
        ctaSlot.classList.remove("hidden");
      } else {
        ctaSlot.classList.add("hidden");
      }
    }
  }

  function syncBossCrewNotice(detail) {
    if (!els.bossCrewNotice) {
      return;
    }
    if (!detail || detail.id === null || detail.id === undefined) {
      setNotice(els.bossCrewNotice, null);
      els.bossCrewNotice.setAttribute("role", "status");
      return;
    }
    if (
      state.selectedBossTicketId !== null &&
      String(detail.id) !== String(state.selectedBossTicketId)
    ) {
      return;
    }
    pruneStaleLaunchNoticesForTicket(detail);
    const noticeEntry = state.bossCrewNotices[String(detail.id)];
    if (noticeEntry && noticeEntry.message) {
      const variant = noticeEntry.variant || (noticeEntry.isDanger ? "danger" : "warn");
      setNotice(els.bossCrewNotice, noticeEntry.message, variant);
      els.bossCrewNotice.setAttribute("role", variant === "danger" ? "alert" : "status");
    } else {
      setNotice(els.bossCrewNotice, null);
      els.bossCrewNotice.setAttribute("role", "status");
    }
  }

  function renderBossComposerPreview() {
    if (!els.bossDialoguePreview) {
      return;
    }
    clearNode(els.bossDialoguePreview);
    const draft = els.bossDialogueInput ? els.bossDialogueInput.value : "";
    els.bossDialoguePreview.appendChild(
      renderMarkdownToFragment(draft, "Nothing to preview yet.")
    );
  }

  function setBossComposerMode(mode) {
    const resolved = mode === "preview" ? "preview" : "write";
    state.bossComposerMode = resolved;
    const isPreview = resolved === "preview";

    if (els.bossDialogueModeWrite) {
      els.bossDialogueModeWrite.classList.toggle("is-active", !isPreview);
      els.bossDialogueModeWrite.setAttribute("aria-pressed", String(!isPreview));
    }
    if (els.bossDialogueModePreview) {
      els.bossDialogueModePreview.classList.toggle("is-active", isPreview);
      els.bossDialogueModePreview.setAttribute("aria-pressed", String(isPreview));
    }
    if (els.bossDialogueInput) {
      els.bossDialogueInput.classList.toggle("hidden", isPreview);
    }
    if (els.bossDialoguePreview) {
      els.bossDialoguePreview.classList.toggle("hidden", !isPreview);
      if (isPreview) {
        renderBossComposerPreview();
      }
    }
  }

  function setBossStartCrewButtonVariant(isCompletedQuiet) {
    if (!els.bossStartCrewBtn) {
      return;
    }
    if (isCompletedQuiet) {
      els.bossStartCrewBtn.classList.remove("btn-primary");
      els.bossStartCrewBtn.classList.add("btn-secondary");
    } else {
      els.bossStartCrewBtn.classList.add("btn-primary");
      els.bossStartCrewBtn.classList.remove("btn-secondary");
    }
  }

  function renderBossCrewMeta(run) {
    if (!els.bossCrewMeta) {
      return;
    }
    if (!run) {
      els.bossCrewMeta.textContent = "";
      els.bossCrewMeta.classList.add("hidden");
      setCustomTooltip(els.bossCrewMeta, "");
      return;
    }
    const metaText = formatCrewOriginPortMeta(run);
    if (!metaText) {
      els.bossCrewMeta.textContent = "";
      els.bossCrewMeta.classList.add("hidden");
      setCustomTooltip(els.bossCrewMeta, "");
      return;
    }
    els.bossCrewMeta.textContent = metaText;
    els.bossCrewMeta.classList.remove("hidden");
    setCustomTooltip(els.bossCrewMeta, formatCrewWorktreeTooltip(run), `Crew metadata: ${metaText}`);
  }

  function formatAllCrewSlotsBusyTooltip(liveRuns, maxSlots) {
    const runs = Array.isArray(liveRuns) ? liveRuns : [];
    const lines = runs.map(
      (run, idx) => `${run.crew_id || `Crew ${idx + 1}`}: ${run.ticket_key} (${run.project})`
    );
    if (lines.length === 0) {
      return `All ${maxSlots} crew slots are currently busy.`;
    }
    return `All ${maxSlots} crew slots are busy:\n${lines.join("\n")}`;
  }

  function openBossRerunDoneConfirm() {
    if (
      !state.selectedBossTicketDetail ||
      String(state.selectedBossTicketDetail.id) !== String(state.selectedBossTicketId)
    ) {
      return;
    }
    const detail = state.selectedBossTicketDetail;
    const ticketIdKey = String(detail.id);
    const isDone = String(detail.status || "").trim().toLowerCase() === "done";
    if (!isDone) {
      return;
    }
    if (
      state.bossLaunchingTicketIds.has(ticketIdKey) ||
      state.bossReopeningTicketIds.has(ticketIdKey)
    ) {
      return;
    }
    const currentRun = getEffectiveTicketRun(detail);
    if (currentRun && currentRun.status === "running") {
      return;
    }
    if (getLiveCrewRuns().length >= getMaxConcurrentCrews()) {
      return;
    }
    state.bossRerunDoneConfirmTicketId = ticketIdKey;
    hideDarkTooltip();
    renderBossCrewControls(detail);
    if (
      els.bossRerunDoneCancelBtn &&
      typeof els.bossRerunDoneCancelBtn.focus === "function"
    ) {
      els.bossRerunDoneCancelBtn.focus();
    }
  }

  function closeBossRerunDoneConfirm({ restoreFocus = false } = {}) {
    if (state.bossRerunDoneConfirmTicketId === null) {
      return;
    }
    state.bossRerunDoneConfirmTicketId = null;
    hideDarkTooltip();
    if (
      state.selectedBossTicketDetail &&
      String(state.selectedBossTicketDetail.id) === String(state.selectedBossTicketId)
    ) {
      renderBossCrewControls(state.selectedBossTicketDetail);
    } else if (els.bossRerunDoneConfirm) {
      els.bossRerunDoneConfirm.classList.add("hidden");
    }
    if (
      restoreFocus &&
      els.bossRerunDoneBtn &&
      !els.bossRerunDoneBtn.classList.contains("hidden") &&
      !els.bossRerunDoneBtn.disabled &&
      typeof els.bossRerunDoneBtn.focus === "function"
    ) {
      els.bossRerunDoneBtn.focus();
    }
  }

  function renderBossRerunDoneControls(
    detail,
    {
      isDone = false,
      isThisRunning = false,
      isLaunching = false,
      isReopening = false,
      isAllSlotsBusy = false,
      allBusyTip = "",
    } = {}
  ) {
    const wrap = els.bossRerunDoneWrap;
    const triggerBtn = els.bossRerunDoneBtn;
    const confirmBox = els.bossRerunDoneConfirm;
    const confirmBtn = els.bossRerunDoneConfirmBtn;
    const cancelBtn = els.bossRerunDoneCancelBtn;

    const ticketIdKey =
      detail && detail.id !== null && detail.id !== undefined ? String(detail.id) : null;
    const shouldShow = Boolean(detail && isDone && !isThisRunning && !isLaunching);

    if (!shouldShow) {
      if (ticketIdKey !== null && state.bossRerunDoneConfirmTicketId === ticketIdKey) {
        state.bossRerunDoneConfirmTicketId = null;
      }
      if (wrap) {
        wrap.classList.add("hidden");
      }
      if (confirmBox) {
        confirmBox.classList.add("hidden");
      }
      if (triggerBtn) {
        triggerBtn.classList.remove("hidden");
        triggerBtn.disabled = true;
        triggerBtn.removeAttribute("aria-label");
        setCustomTooltip(triggerBtn, "");
      }
      if (confirmBtn) {
        confirmBtn.disabled = true;
        confirmBtn.removeAttribute("aria-label");
        setCustomTooltip(confirmBtn, "");
      }
      if (cancelBtn) {
        cancelBtn.disabled = true;
      }
      return;
    }

    if (!wrap) {
      return;
    }

    wrap.classList.remove("hidden");
    const isConfirmOpen =
      ticketIdKey !== null && state.bossRerunDoneConfirmTicketId === ticketIdKey;
    const isBlocked = Boolean(isAllSlotsBusy || isReopening || isLaunching);

    if (isConfirmOpen && confirmBox) {
      if (triggerBtn) {
        triggerBtn.classList.add("hidden");
        triggerBtn.disabled = true;
        triggerBtn.removeAttribute("aria-label");
        setCustomTooltip(triggerBtn, "");
      }
      confirmBox.classList.remove("hidden");
      if (confirmBtn) {
        confirmBtn.disabled = isBlocked;
        if (isAllSlotsBusy && allBusyTip) {
          setCustomTooltip(
            confirmBtn,
            allBusyTip,
            "Confirm Rerun — disabled because all crew slots are busy"
          );
        } else {
          confirmBtn.removeAttribute("aria-label");
          setCustomTooltip(confirmBtn, "");
        }
      }
      if (cancelBtn) {
        cancelBtn.disabled = Boolean(isReopening || isLaunching);
      }
    } else {
      if (confirmBox) {
        confirmBox.classList.add("hidden");
      }
      if (confirmBtn) {
        confirmBtn.disabled = true;
        confirmBtn.removeAttribute("aria-label");
        setCustomTooltip(confirmBtn, "");
      }
      if (cancelBtn) {
        cancelBtn.disabled = false;
      }
      if (triggerBtn) {
        triggerBtn.classList.remove("hidden");
        triggerBtn.disabled = isBlocked;
        if (isAllSlotsBusy && allBusyTip) {
          setCustomTooltip(
            triggerBtn,
            allBusyTip,
            "Rerun — disabled because all crew slots are busy"
          );
        } else {
          triggerBtn.removeAttribute("aria-label");
          setCustomTooltip(triggerBtn, "");
        }
      }
    }
  }

  function renderBossReopenButton(
    detail,
    { isThisRunning = false, isReopening = false, isLaunching = false } = {}
  ) {
    if (!els.bossReopenTicketBtn) {
      return;
    }
    if (!detail || !isTicketStatusReopenable(detail.status)) {
      els.bossReopenTicketBtn.classList.add("hidden");
      els.bossReopenTicketBtn.disabled = true;
      els.bossReopenTicketBtn.textContent = "Reopen Ticket";
      els.bossReopenTicketBtn.setAttribute("aria-busy", "false");
      els.bossReopenTicketBtn.removeAttribute("aria-label");
      setCustomTooltip(els.bossReopenTicketBtn, "");
      return;
    }

    els.bossReopenTicketBtn.classList.remove("hidden");
    if (isReopening) {
      els.bossReopenTicketBtn.disabled = true;
      els.bossReopenTicketBtn.textContent = "Reopening…";
      els.bossReopenTicketBtn.setAttribute("aria-busy", "true");
      els.bossReopenTicketBtn.removeAttribute("aria-label");
      setCustomTooltip(els.bossReopenTicketBtn, "");
      return;
    }

    els.bossReopenTicketBtn.textContent = "Reopen Ticket";
    els.bossReopenTicketBtn.setAttribute("aria-busy", "false");
    if (isThisRunning || isLaunching) {
      els.bossReopenTicketBtn.disabled = true;
      setCustomTooltip(
        els.bossReopenTicketBtn,
        isLaunching
          ? "Cannot reopen while launching a crew run for this ticket."
          : "Cannot reopen while a crew run is active for this ticket.",
        isLaunching
          ? "Reopen Ticket — disabled while launching a crew run for this ticket"
          : "Reopen Ticket — disabled while a crew run is active for this ticket"
      );
      return;
    }

    els.bossReopenTicketBtn.disabled = false;
    els.bossReopenTicketBtn.removeAttribute("aria-label");
    setCustomTooltip(els.bossReopenTicketBtn, "");
  }

  function setBossCrewSkipToggleVisibility(visible) {
    const toggleEl =
      els.bossCrewSkipToggle ||
      (els.bossCrewSkipUi && typeof els.bossCrewSkipUi.closest === "function"
        ? els.bossCrewSkipUi.closest(".boss-crew-skip-toggle")
        : null);
    if (!toggleEl) {
      return;
    }
    if (visible) {
      toggleEl.classList.remove("hidden");
      toggleEl.hidden = false;
    } else {
      toggleEl.classList.add("hidden");
      toggleEl.hidden = true;
    }
  }

  function formatCompactElapsed(totalSeconds) {
    const secs = Math.max(0, Math.floor(Number(totalSeconds) || 0));
    if (secs < 60) {
      return `${secs}s`;
    }
    const mins = Math.floor(secs / 60);
    const remSecs = secs % 60;
    if (mins < 60) {
      return `${mins}m ${String(remSecs).padStart(2, "0")}s`;
    }
    const hours = Math.floor(mins / 60);
    const remMins = mins % 60;
    return `${hours}h ${String(remMins).padStart(2, "0")}m`;
  }

  function computeElapsedSeconds(startIso, endIso = null) {
    if (!startIso) return null;
    const startMs = Date.parse(startIso);
    if (!Number.isFinite(startMs)) return null;
    const endMs = endIso ? Date.parse(endIso) : Date.now();
    if (!Number.isFinite(endMs)) return null;
    return Math.max(0, Math.floor((endMs - startMs) / 1000));
  }

  function computeAverageTicketShipSeconds() {
    const runs =
      state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
    const durations = [];
    for (const run of runs) {
      if (!run || run.status !== "succeeded") continue;
      if (typeof run.total_duration_sec === "number" && run.total_duration_sec > 0) {
        durations.push(run.total_duration_sec);
      } else if (run.started_at && run.finished_at) {
        const diff = computeElapsedSeconds(run.started_at, run.finished_at);
        if (diff !== null && diff > 0) durations.push(diff);
      }
    }
    if (durations.length === 0) return null;
    return Math.round(durations.reduce((a, b) => a + b, 0) / durations.length);
  }

  function findStageTimingSeconds(run, nodeKind, cycleNum) {
    if (!run || !Array.isArray(run.stage_timings) || run.stage_timings.length === 0) {
      return null;
    }
    const kind = String(nodeKind || "").toLowerCase();
    for (const entry of run.stage_timings) {
      if (!entry || !entry.stage) continue;
      const st = String(entry.stage).toUpperCase();
      let matched = false;
      if (kind === "spec" && (st === "BOSS-PLAN" || st === "RESEARCH")) matched = true;
      else if (kind === "design" && st === "UI-DESIGNER") matched = true;
      else if (kind === "dev" && cycleNum && st === `DEV-C${cycleNum}`) matched = true;
      else if (kind === "qa" && cycleNum && st.includes(`QA-C${cycleNum}`)) matched = true;
      else if (kind === "ui" && cycleNum && st.includes(`UI-GRADER-C${cycleNum}`)) matched = true;
      else if (kind === "ship" && st === "BOSS-SHIP") matched = true;
      if (matched) {
        if (typeof entry.duration_sec === "number" && entry.duration_sec >= 0) {
          return entry.duration_sec;
        }
        if (entry.started_at) {
          return computeElapsedSeconds(entry.started_at, entry.finished_at || null);
        }
      }
    }
    return null;
  }

  function formatCrewSlotElapsedLabel(stageStartIso, runStartIso) {
    const stageSec = computeElapsedSeconds(stageStartIso || runStartIso);
    const totalSec = computeElapsedSeconds(runStartIso);
    if (stageSec === null && totalSec === null) return "";
    if (stageSec !== null && totalSec !== null && Math.abs(totalSec - stageSec) >= 5) {
      return `${formatCompactElapsed(stageSec)} (Total ${formatCompactElapsed(totalSec)})`;
    }
    return formatCompactElapsed(totalSec !== null ? totalSec : stageSec);
  }

  function syncCrewElapsedTicker() {
    if (typeof document === "undefined" || typeof document.querySelectorAll !== "function") {
      return;
    }
    let nodes = null;
    try {
      nodes = document.querySelectorAll("[data-crew-elapsed-run]");
    } catch {
      return;
    }
    const hasLive = Boolean(nodes && nodes.length > 0);
    if (!hasLive) {
      if (state.crewElapsedTimerId !== null) {
        clearInterval(state.crewElapsedTimerId);
        state.crewElapsedTimerId = null;
      }
      return;
    }
    const tick = () => {
      if (typeof document === "undefined" || typeof document.querySelectorAll !== "function") {
        return;
      }
      let liveNodes = null;
      try {
        liveNodes = document.querySelectorAll("[data-crew-elapsed-run]");
      } catch {
        return;
      }
      for (const elNode of liveNodes || []) {
        if (!elNode || typeof elNode.getAttribute !== "function") continue;
        const runStart = elNode.getAttribute("data-crew-elapsed-run") || "";
        const stageStart = elNode.getAttribute("data-crew-elapsed-stage") || "";
        const prefix = elNode.getAttribute("data-crew-elapsed-prefix") || "";
        const label =
          prefix === "Running · "
            ? `Running · ${formatCompactElapsed(computeElapsedSeconds(runStart))}`
            : formatCrewSlotElapsedLabel(stageStart, runStart);
        if (label && elNode.textContent !== label) {
          elNode.textContent = label;
        }
      }
    };
    if (state.crewElapsedTimerId === null && typeof setInterval === "function") {
      state.crewElapsedTimerId = setInterval(tick, 1000);
    }
  }

  function renderBossBumpButton(detail, { isThisRunning = false, isDone = false, isLaunching = false } = {}) {
    if (!els.bossBumpTicketBtn) return;
    if (!detail || isDone || isThisRunning || isLaunching) {
      els.bossBumpTicketBtn.classList.add("hidden");
      els.bossBumpTicketBtn.classList.remove("is-bumped");
      els.bossBumpTicketBtn.disabled = true;
      setCustomTooltip(els.bossBumpTicketBtn, "");
      return;
    }
    const ticketIdKey = String(detail.id);
    const isBumping = state.bossBumpingTicketIds.has(ticketIdKey);
    const isBumped = Number(detail.priority || 0) > 0;
    els.bossBumpTicketBtn.classList.remove("hidden");
    els.bossBumpTicketBtn.classList.toggle("is-bumped", isBumped);
    els.bossBumpTicketBtn.disabled = isBumping;
    if (isBumping) {
      els.bossBumpTicketBtn.textContent = isBumped ? "Clearing…" : "Bumping…";
    } else if (isBumped) {
      els.bossBumpTicketBtn.textContent = "Bumped ↑ · Clear";
      setCustomTooltip(
        els.bossBumpTicketBtn,
        "Ticket is prioritized #1 in Autopilot queue — click to clear priority"
      );
    } else {
      els.bossBumpTicketBtn.textContent = "Bump ↑";
      setCustomTooltip(
        els.bossBumpTicketBtn,
        "Push this ticket to #1 so Autopilot picks it up next"
      );
    }
  }

  async function handleBossBumpTicketClick() {
    const detail = state.selectedBossTicketDetail;
    if (!detail || !detail.id) return;
    const ticketIdKey = String(detail.id);
    if (state.bossBumpingTicketIds.has(ticketIdKey)) return;
    const isBumped = Number(detail.priority || 0) > 0;
    const action = isBumped ? "unbump" : "bump";
    state.bossBumpingTicketIds.add(ticketIdKey);
    renderBossBumpButton(detail);
    try {
      const resp = await fetch(`/api/tickets/${encodeURIComponent(detail.ticket_key || detail.id)}/${action}`, {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      if (!resp.ok) {
        const errPayload = await resp.json().catch(() => null);
        throw new Error(
          (errPayload && errPayload.detail) || `Failed to ${action} ticket (HTTP ${resp.status})`
        );
      }
      const updated = await resp.json();
      if (state.selectedBossTicketDetail && String(state.selectedBossTicketDetail.id) === ticketIdKey) {
        state.selectedBossTicketDetail = updated;
        renderBossTicketDetail(updated);
      }
      if (typeof refreshAll === "function") {
        void refreshAll({ quiet: true });
      }
    } catch (err) {
      setNotice(els.bossDialogueError, err && err.message ? err.message : `Could not ${action} ticket`, true);
    } finally {
      state.bossBumpingTicketIds.delete(ticketIdKey);
      if (state.selectedBossTicketDetail && String(state.selectedBossTicketDetail.id) === ticketIdKey) {
        renderBossBumpButton(state.selectedBossTicketDetail);
      }
    }
  }

  function renderBossCrewControls(detail) {
    if (!els.bossStartCrewBtn || !els.bossCrewStatusBadge) {
      return;
    }
    if (!detail) {
      state.bossRerunDoneConfirmTicketId = null;
      setBossCrewSkipToggleVisibility(true);
      setBossStartCrewButtonVariant(false);
      els.bossStartCrewBtn.disabled = true;
      els.bossStartCrewBtn.textContent = "Start Crew";
      setCustomTooltip(els.bossStartCrewBtn, "");
      renderBossBumpButton(null);
      renderBossReopenButton(null);
      renderBossRerunDoneControls(null);
      setBadge(els.bossCrewStatusBadge, "Ready", "neutral");
      setCustomTooltip(els.bossCrewStatusBadge, "");
      renderBossCrewMeta(null);
      syncBossCrewNotice(null);
      state.bossWorkflowActiveDetail = null;
      renderBossCrewStepper(null);
      renderBossCrewFriction(null, null);
      if (els.bossCrewLogBox) {
        els.bossCrewLogBox.classList.add("hidden");
      }
      if (els.bossCrewLogTail && typeof els.bossCrewLogTail.removeAttribute === "function") {
        els.bossCrewLogTail.removeAttribute("data-log-ticket-id");
      }
      return;
    }

    syncBossCrewNotice(detail);

    const isResearch = isResearchProject(detail.project);
    setBossCrewSkipToggleVisibility(!isResearch);

    const ticketIdKey = String(detail.id);
    const isReopening = state.bossReopeningTicketIds.has(ticketIdKey);
    const isLaunching = state.bossLaunchingTicketIds.has(ticketIdKey);
    const ticketRun = getEffectiveTicketRun(detail);
    const liveRuns = getLiveCrewRuns();
    const maxSlots = getMaxConcurrentCrews();
    const isThisRunning = Boolean(ticketRun && ticketRun.status === "running");
    const isDone = String(detail.status || "").trim().toLowerCase() === "done";
    const isAllSlotsBusy = !isThisRunning && !isLaunching && liveRuns.length >= maxSlots;
    const allBusyTip = isAllSlotsBusy ? formatAllCrewSlotsBusyTooltip(liveRuns, maxSlots) : "";

    if (isLaunching) {
      setBossStartCrewButtonVariant(false);
      els.bossStartCrewBtn.disabled = true;
      els.bossStartCrewBtn.textContent = isResearch ? "Starting Research…" : "Starting…";
      setCustomTooltip(els.bossStartCrewBtn, "");
      setBadge(
        els.bossCrewStatusBadge,
        isResearch ? "Starting Research…" : "Starting…",
        "info"
      );
      setCustomTooltip(els.bossCrewStatusBadge, "");
      renderBossCrewMeta(null);
      renderBossBumpButton(detail, { isThisRunning: false, isDone, isLaunching: true });
      renderBossReopenButton(detail, { isThisRunning: false, isReopening, isLaunching: true });
      renderBossRerunDoneControls(detail, {
        isDone,
        isThisRunning: false,
        isLaunching: true,
        isReopening,
        isAllSlotsBusy: false,
        allBusyTip: "",
      });
      state.bossWorkflowActiveDetail = null;
      renderBossCrewStepper(null);
      renderBossCrewFriction(null, detail);
      if (els.bossCrewLogBox) {
        els.bossCrewLogBox.classList.add("hidden");
      }
      if (els.bossCrewLogTail && typeof els.bossCrewLogTail.removeAttribute === "function") {
        els.bossCrewLogTail.removeAttribute("data-log-ticket-id");
      }
      return;
    }

    if (isThisRunning) {
      setBossStartCrewButtonVariant(false);
      els.bossStartCrewBtn.disabled = true;
      els.bossStartCrewBtn.textContent = isResearch ? "Research Running…" : "Crew Running…";
      setCustomTooltip(els.bossStartCrewBtn, "");
      const badgeLabel = formatSelectedHeaderCrewBadgeLabel(ticketRun);
      els.bossCrewStatusBadge.textContent = badgeLabel;
      els.bossCrewStatusBadge.className = "badge badge-info is-live-running";
      setCustomTooltip(els.bossCrewStatusBadge, formatCrewRunLiveTooltip(ticketRun), badgeLabel);
      renderBossCrewMeta(ticketRun);
    } else if (isDone) {
      setBossStartCrewButtonVariant(true);
      els.bossStartCrewBtn.disabled = true;
      els.bossStartCrewBtn.textContent = "Completed";
      setCustomTooltip(els.bossStartCrewBtn, "");
      if (ticketRun && ticketRun.status === "succeeded") {
        setBadge(
          els.bossCrewStatusBadge,
          isResearch ? "Research Done (exit 0)" : "Shipped (exit 0)",
          "ok"
        );
      } else {
        setBadge(els.bossCrewStatusBadge, "Ticket Done", "ok");
      }
      setCustomTooltip(els.bossCrewStatusBadge, "");
      renderBossCrewMeta(ticketRun);
    } else if (isAllSlotsBusy) {
      setBossStartCrewButtonVariant(false);
      els.bossStartCrewBtn.disabled = true;
      els.bossStartCrewBtn.textContent = "All Crews Busy";
      setCustomTooltip(els.bossStartCrewBtn, allBusyTip, "All Crews Busy");
      const busyBadgeLabel = `${liveRuns.length}/${maxSlots} Crews Busy`;
      setBadge(els.bossCrewStatusBadge, busyBadgeLabel, "warn");
      const busyTip = liveRuns
        .map((run, idx) => `${run.crew_id || `Crew ${idx + 1}`}: ${run.ticket_key} (${run.project})`)
        .join("\n");
      setCustomTooltip(els.bossCrewStatusBadge, busyTip, busyBadgeLabel);
      renderBossCrewMeta(null);
    } else {
      setBossStartCrewButtonVariant(false);
      els.bossStartCrewBtn.disabled = isReopening;
      setCustomTooltip(els.bossStartCrewBtn, "");
      const isFailedRun = Boolean(ticketRun && ticketRun.status === "failed");
      if (isResearch) {
        els.bossStartCrewBtn.textContent = isFailedRun ? "Rerun Research" : "Start Research";
      } else {
        els.bossStartCrewBtn.textContent = isFailedRun ? "Rerun Crew" : "Start Crew";
      }
      if (isFailedRun) {
        setBadge(
          els.bossCrewStatusBadge,
          `Last run failed (exit ${ticketRun.exit_code ?? "?"})`,
          "danger"
        );
      } else if (ticketRun && ticketRun.status === "succeeded") {
        setBadge(els.bossCrewStatusBadge, "Last run succeeded", "ok");
      } else {
        setBadge(els.bossCrewStatusBadge, "Ready", "neutral");
      }
      setCustomTooltip(els.bossCrewStatusBadge, "");
      renderBossCrewMeta(ticketRun);
    }

    if (isReopening) {
      els.bossStartCrewBtn.disabled = true;
    }
    renderBossBumpButton(detail, { isThisRunning, isDone, isLaunching: false });
    renderBossReopenButton(detail, { isThisRunning, isReopening, isLaunching: false });
    renderBossRerunDoneControls(detail, {
      isDone,
      isThisRunning,
      isLaunching: false,
      isReopening,
      isAllSlotsBusy,
      allBusyTip,
    });

    state.bossWorkflowActiveDetail = detail;
    renderBossCrewStepper(ticketRun);
    renderBossCrewFriction(ticketRun, detail);

    if (els.bossCrewLogBox && els.bossCrewLogTail && els.bossCrewLogMeta) {
      const hasLocalLog = Boolean(
        ticketRun &&
          ((typeof ticketRun.log_file === "string" && ticketRun.log_file.trim()) ||
            (typeof ticketRun.log_tail === "string" && ticketRun.log_tail.trim()))
      );
      if (hasLocalLog) {
        els.bossCrewLogBox.classList.remove("hidden");
        const metaParts = [
          ticketRun.crew_id || null,
          ticketRun.ticket_key,
          ticketRun.status.toUpperCase(),
          ticketRun.pid ? `PID ${ticketRun.pid}` : null,
          `Started ${formatTimestamp(ticketRun.started_at)}`,
        ].filter(Boolean);
        const nextMetaText = metaParts.join(" · ");
        if (els.bossCrewLogMeta.textContent !== nextMetaText) {
          els.bossCrewLogMeta.textContent = nextMetaText;
        }

        const logEl = els.bossCrewLogTail;
        const ticketIdKey = String(detail.id);
        const prevLogTicketId =
          typeof logEl.getAttribute === "function"
            ? logEl.getAttribute("data-log-ticket-id") || ""
            : "";
        const isTicketSwitchForLog = prevLogTicketId !== ticketIdKey;
        const nextLogText =
          ticketRun.log_tail && ticketRun.log_tail.trim()
            ? ticketRun.log_tail
            : "Crew launched — waiting for log output…";

        const prevScrollTop =
          typeof logEl.scrollTop === "number" && Number.isFinite(logEl.scrollTop)
            ? logEl.scrollTop
            : 0;
        const prevScrollHeight =
          typeof logEl.scrollHeight === "number" && Number.isFinite(logEl.scrollHeight)
            ? logEl.scrollHeight
            : 0;
        const prevClientHeight =
          typeof logEl.clientHeight === "number" && Number.isFinite(logEl.clientHeight)
            ? logEl.clientHeight
            : 0;
        const wasPinnedToBottom = prevScrollHeight - prevScrollTop - prevClientHeight <= 24;

        let detailsJustOpened = false;
        if (els.bossCrewLogDetails) {
          const savedOpen = state.bossCrewLogExpanded[ticketIdKey];
          const shouldOpen = savedOpen !== undefined ? Boolean(savedOpen) : false;
          els.bossCrewLogDetails.dataset.ticketId = ticketIdKey;
          if (els.bossCrewLogDetails.open !== shouldOpen) {
            els.bossCrewLogDetails.dataset.programmaticOpen = String(shouldOpen);
            els.bossCrewLogDetails.open = shouldOpen;
            if (shouldOpen) {
              detailsJustOpened = true;
            }
          }
        }

        const textChanged = logEl.textContent !== nextLogText;
        if (textChanged) {
          logEl.textContent = nextLogText;
        }
        if (typeof logEl.setAttribute === "function") {
          logEl.setAttribute("data-log-ticket-id", ticketIdKey);
        }

        if (isTicketSwitchForLog || detailsJustOpened) {
          logEl.scrollTop = logEl.scrollHeight;
          if (logEl.dataset) {
            logEl.dataset.scrollAutoFollowed = "1";
          }
        } else if (textChanged) {
          if (wasPinnedToBottom) {
            logEl.scrollTop = logEl.scrollHeight;
            if (logEl.dataset) {
              logEl.dataset.scrollAutoFollowed = "1";
            }
          } else {
            logEl.scrollTop = prevScrollTop;
          }
        }
      } else {
        els.bossCrewLogBox.classList.add("hidden");
      }
    }
  }

  function isCrewRunSelected(run) {
    if (!run) {
      return false;
    }
    if (state.selectedBossTicketDetail && crewRunMatchesTicket(run, state.selectedBossTicketDetail)) {
      return true;
    }
    if (state.selectedBossTicketId !== null && state.selectedBossTicketId !== undefined) {
      const matched = findTicketInListForRun(run);
      if (matched && String(matched.id) === String(state.selectedBossTicketId)) {
        return true;
      }
      if (
        run.ticket_id !== null &&
        run.ticket_id !== undefined &&
        String(run.ticket_id) === String(state.selectedBossTicketId)
      ) {
        return true;
      }
    }
    return false;
  }

  function isMobileBossViewport() {
    if (typeof window.matchMedia === "function") {
      const mq = window.matchMedia("(max-width: 767px)");
      if (mq && typeof mq.matches === "boolean") {
        return mq.matches;
      }
    }
    return (
      typeof window.innerWidth === "number" &&
      window.innerWidth > 0 &&
      window.innerWidth <= 767
    );
  }

  function prefersReducedMotion() {
    if (typeof window.matchMedia === "function") {
      const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
      if (mq && typeof mq.matches === "boolean") {
        return mq.matches;
      }
    }
    return false;
  }

  function getScrollBehavior() {
    return prefersReducedMotion() ? "auto" : "smooth";
  }

  function getWindowScrollY() {
    if (typeof window.scrollY === "number" && Number.isFinite(window.scrollY)) {
      return Math.max(0, window.scrollY);
    }
    if (typeof window.pageYOffset === "number" && Number.isFinite(window.pageYOffset)) {
      return Math.max(0, window.pageYOffset);
    }
    return 0;
  }

  function resolveBossTicketKey(ticketId, fallbackKey = "") {
    if (typeof fallbackKey === "string" && fallbackKey.trim()) {
      return fallbackKey.trim();
    }
    if (
      state.selectedBossTicketDetail &&
      ticketId !== null &&
      ticketId !== undefined &&
      String(state.selectedBossTicketDetail.id) === String(ticketId) &&
      state.selectedBossTicketDetail.ticket_key
    ) {
      return state.selectedBossTicketDetail.ticket_key;
    }
    const allTickets =
      state.latestTickets && Array.isArray(state.latestTickets.tickets)
        ? state.latestTickets.tickets
        : [];
    const found = allTickets.find((t) => String(t.id) === String(ticketId));
    if (found && found.ticket_key) {
      return found.ticket_key;
    }
    const liveRuns = getLiveCrewRuns();
    const foundRun = liveRuns.find(
      (r) =>
        r &&
        r.ticket_id !== null &&
        r.ticket_id !== undefined &&
        String(r.ticket_id) === String(ticketId) &&
        r.ticket_key
    );
    if (foundRun) {
      return foundRun.ticket_key;
    }
    if (ticketId !== null && ticketId !== undefined && String(ticketId).trim()) {
      return `#${ticketId}`;
    }
    return "—";
  }

  function syncBossMobileDetailTicketKey(ticketKey) {
    if (!els.bossMobileDetailTicketKey) {
      return;
    }
    const label =
      typeof ticketKey === "string" && ticketKey.trim()
        ? ticketKey.trim()
        : resolveBossTicketKey(state.selectedBossTicketId);
    els.bossMobileDetailTicketKey.textContent = label || "—";
  }

  function clearBossDetailFetchErrorNotice() {
    if (!state.bossDetailFetchError) {
      return;
    }
    state.bossDetailFetchError = null;
    if (els.bossTicketsNotice) {
      const listError = state.latestTickets ? state.latestTickets.error : null;
      const isUnavailable = Boolean(
        state.latestTickets && state.latestTickets.status === "unavailable"
      );
      setNotice(els.bossTicketsNotice, listError, isUnavailable);
    }
  }

  function scrollBossMobileDetailIntoView() {
    if (!isMobileBossViewport()) {
      return;
    }
    const scrollTarget = els.bossMobileDetailBar || els.bossTicketsPanel;
    if (scrollTarget && typeof scrollTarget.scrollIntoView === "function") {
      scrollTarget.scrollIntoView({
        behavior: getScrollBehavior(),
        block: "start",
      });
    }
  }

  function setBossMobileView(
    view,
    {
      scroll = false,
      restoreScroll = false,
      focusReturn = false,
      ticketKey = "",
      fromPopstate = false,
    } = {}
  ) {
    const nextView = view === "detail" ? "detail" : "list";
    const prevView = state.bossMobileView;

    if (nextView === "detail" && prevView === "list") {
      state.bossMobileListScrollY = getWindowScrollY();
      const curHash =
        typeof window !== "undefined" && window.location ? String(window.location.hash || "") : "";
      const isDeepLinkHash = BOSS_TICKET_HASH_RE.test(curHash.replace(/^#/, ""));
      if (
        isMobileBossViewport() &&
        !isDeepLinkHash &&
        !(state.uberAgent && state.uberAgent.open) &&
        !state.bossMobileDetailHistoryPushed &&
        typeof window !== "undefined" &&
        window.history &&
        typeof window.history.pushState === "function"
      ) {
        try {
          const prevState =
            window.history.state && typeof window.history.state === "object"
              ? window.history.state
              : {};
          window.history.pushState({ ...prevState, __hqBossMobileDetail: true }, "");
          state.bossMobileDetailHistoryPushed = true;
        } catch (_histErr) {
          state.bossMobileDetailHistoryPushed = false;
        }
      }
    } else if (nextView === "list" && prevView === "detail" && state.bossMobileDetailHistoryPushed) {
      state.bossMobileDetailHistoryPushed = false;
      if (
        !fromPopstate &&
        typeof window !== "undefined" &&
        window.history &&
        window.history.state &&
        typeof window.history.state === "object" &&
        window.history.state.__hqBossMobileDetail &&
        typeof window.history.back === "function"
      ) {
        state.ignoringOverlayPopstate = true;
        try {
          window.history.back();
        } catch (_backErr) {
          state.ignoringOverlayPopstate = false;
        }
      }
    }

    state.bossMobileView = nextView;
    if (els.bossTicketsPanel) {
      if (els.bossTicketsPanel.dataset) {
        els.bossTicketsPanel.dataset.mobileView = nextView;
      }
      if (typeof els.bossTicketsPanel.setAttribute === "function") {
        els.bossTicketsPanel.setAttribute("data-mobile-view", nextView);
      }
    }

    if (nextView === "detail") {
      syncBossMobileDetailTicketKey(ticketKey);
      if (state.bossDialogueNeedsAnchorOnTabShow && els.bossDialogueViewport) {
        const vpMetrics = getBossDialogueScrollMetrics(els.bossDialogueViewport);
        if (vpMetrics.hasLayoutMetrics) {
          state.bossDialogueNeedsAnchorOnTabShow = false;
          scrollBossDialogueToBottom(els.bossDialogueViewport, { smooth: false });
          updateBossDialogueJumpLatest();
        }
      }
      if (scroll && isMobileBossViewport()) {
        scrollBossMobileDetailIntoView();
      }
    } else {
      if (prevView === "detail" && els.bossDialogueViewport) {
        state.bossDialogueNeedsAnchorOnTabShow = true;
      }
      if (state.bossDialogueModalOpen) {
        closeBossDialogueModal({ restoreFocus: false, preserveNavigation: true });
      }
      clearBossDetailFetchErrorNotice();
      if (restoreScroll && isMobileBossViewport() && typeof window.scrollTo === "function") {
        window.scrollTo({
          top: state.bossMobileListScrollY,
          behavior: getScrollBehavior(),
        });
      }
      if (focusReturn) {
        let focusTarget = null;
        if (els.bossTicketList && typeof els.bossTicketList.querySelector === "function") {
          focusTarget = els.bossTicketList.querySelector(".boss-ticket-card.is-selected");
        }
        if (
          !focusTarget &&
          els.bossTicketsStatusBar &&
          typeof els.bossTicketsStatusBar.querySelector === "function"
        ) {
          focusTarget = els.bossTicketsStatusBar.querySelector("button");
        }
        if (!focusTarget) {
          focusTarget = els.bossTicketsStatusBar;
        }
        if (focusTarget && typeof focusTarget.focus === "function") {
          focusTarget.focus({ preventScroll: true });
        }
      }
    }
  }

  async function selectBossTicketByRun(
    run,
    { openMobileDetail = true, scrollToDetail = true } = {}
  ) {
    if (!run) {
      return;
    }
    const matched = findTicketInListForRun(run);
    if (matched) {
      if (state.bossTicketProjectFilter && matched.project !== state.bossTicketProjectFilter) {
        state.bossTicketProjectFilter = "";
      }
      if (state.bossTicketStatusFilter && matched.status !== state.bossTicketStatusFilter) {
        state.bossTicketStatusFilter = "";
      }
      const allTickets =
        state.latestTickets && Array.isArray(state.latestTickets.tickets)
          ? state.latestTickets.tickets
          : [];
      const idx = allTickets.findIndex((t) => String(t.id) === String(matched.id));
      if (idx >= DEFAULT_BOSS_TICKETS_LIMIT) {
        state.bossTicketsExpanded = true;
      }
      await selectBossTicket(matched.id, {
        openMobileDetail,
        scrollToDetail,
        ticketKey: matched.ticket_key || run.ticket_key || "",
      });
      return;
    }
    if (run.ticket_id !== null && run.ticket_id !== undefined) {
      await selectBossTicket(run.ticket_id, {
        openMobileDetail,
        scrollToDetail,
        ticketKey: run.ticket_key || "",
      });
      return;
    }
    if (els.bossTicketsNotice) {
      setNotice(
        els.bossTicketsNotice,
        `Ticket ${run.ticket_key || "unknown"} is active but not present in the current ticket list.`,
        false
      );
    }
  }

  function buildActiveCrewSlotCard(run, fallbackSlotName, { context = "boss" } = {}) {
    const isOverview = context === "overview";
    const slotLabel = (run.crew_id && run.crew_id.trim()) || fallbackSlotName;
    const originLabel = formatCrewSourceLabel(run.source);
    const stageLabel = formatCrewLiveActorLabel(run);
    const envLabel = formatCrewEnvLabel(run);
    const matchedTicket = findTicketInListForRun(run);
    const displayTitle =
      (run.title && run.title.trim()) ||
      (matchedTicket && matchedTicket.title) ||
      run.ticket_key;
    const isSelected = !isOverview && isCrewRunSelected(run);

    const cardClass = isOverview
      ? "crew-slot-card overview-crew-slot-card"
      : `crew-slot-card${isSelected ? " is-selected" : ""}`;
    const card = el("button", cardClass);
    card.type = "button";
    card.setAttribute("data-ticket-key", run.ticket_key || "");
    card.setAttribute("data-crew-slot", slotLabel);
    if (!isOverview) {
      card.setAttribute("aria-pressed", String(isSelected));
    }
    const baseAria = `${slotLabel}: ${run.ticket_key} (${run.project}), ${stageLabel}, ${originLabel}`;
    const cardAria = isOverview ? `${baseAria} — open in Boss tab` : baseAria;
    const baseTooltip = formatCrewRunLiveTooltip(run);
    let cardTooltip = baseTooltip;
    if (isOverview) {
      const tipLines = [];
      if (displayTitle && displayTitle !== run.ticket_key) {
        tipLines.push(`${run.ticket_key || "—"}: ${displayTitle}`);
      }
      if (baseTooltip) {
        tipLines.push(baseTooltip);
      }
      if (run.started_at) {
        tipLines.push(`Started: ${formatTimestamp(run.started_at)}`);
      }
      cardTooltip = tipLines.join("\n");
    }
    setCustomTooltip(card, cardTooltip, cardAria);

    const top = el("div", "crew-slot-top");
    const ident = el("div", "crew-slot-ident");
    ident.appendChild(el("span", "badge badge-info is-live-running", slotLabel));
    const ticketKeySpan = el("span", "crew-slot-key mono", run.ticket_key || "—");
    if (run.ticket_key) {
      if (ticketKeySpan.classList && typeof ticketKeySpan.classList.add === "function") {
        ticketKeySpan.classList.add("is-ticket-link");
      }
      setCustomTooltip(
        ticketKeySpan,
        `Open ${run.ticket_key} in nostromo-tickets (:8081)`,
        `Open ${run.ticket_key} in nostromo-tickets`
      );
      if (typeof ticketKeySpan.addEventListener === "function") {
        ticketKeySpan.addEventListener("click", (evt) => {
          if (evt && typeof evt.stopPropagation === "function") {
            evt.stopPropagation();
          }
          if (evt && typeof evt.preventDefault === "function") {
            evt.preventDefault();
          }
          openTicketInTracker(run.ticket_key);
        });
      }
    }
    ident.appendChild(ticketKeySpan);
    ident.appendChild(el("span", "crew-slot-project mono", run.project || "—"));
    top.appendChild(ident);
    top.appendChild(el("span", "badge badge-neutral crew-slot-origin", originLabel));
    card.appendChild(top);

    card.appendChild(el("p", "crew-slot-title", displayTitle));

    const foot = el("div", "crew-slot-foot");
    foot.appendChild(el("span", "crew-slot-stage", stageLabel));
    const elapsedText = formatCrewSlotElapsedLabel(run.stage_started_at, run.started_at);
    if (elapsedText) {
      const elapsedSpan = el("span", "crew-slot-elapsed mono", elapsedText);
      if (run.started_at) {
        elapsedSpan.setAttribute("data-crew-elapsed-run", run.started_at);
      }
      if (run.stage_started_at) {
        elapsedSpan.setAttribute("data-crew-elapsed-stage", run.stage_started_at);
      }
      foot.appendChild(elapsedSpan);
    }
    const envEl = el("span", "crew-slot-env mono", envLabel);
    setCustomTooltip(envEl, formatCrewWorktreeTooltip(run));
    foot.appendChild(envEl);
    card.appendChild(foot);

    card.addEventListener("click", () => {
      if (isOverview) {
        setActiveTab("boss");
      }
      void selectBossTicketByRun(run, { openMobileDetail: true, scrollToDetail: true });
    });
    return card;
  }

  function buildOpenCrewSlotCard(slotLabel) {
    const openCard = el("div", "crew-slot-card-idle");
    openCard.setAttribute("aria-label", `${slotLabel}: Open slot, ready for Boss UI or Autopilot`);
    openCard.appendChild(el("span", "crew-slot-idle-head", `${slotLabel} · Open Slot`));
    openCard.appendChild(
      el("span", "crew-slot-idle-sub", "Ready for Boss UI or Autopilot")
    );
    return openCard;
  }

  function buildOverviewIdleCrewSlotCard(slotLabel) {
    const idleCard = el("div", "overview-crew-slot-idle");
    idleCard.setAttribute("data-crew-slot", slotLabel);
    idleCard.setAttribute("aria-label", `${slotLabel}: Idle — ready for next ticket`);
    const dot = el("span", "overview-crew-slot-idle-dot");
    dot.setAttribute("aria-hidden", "true");
    idleCard.appendChild(dot);
    idleCard.appendChild(
      el("span", "overview-crew-slot-idle-text", `${slotLabel} · Idle — ready for next ticket`)
    );
    return idleCard;
  }

  function getStandaloneAgentRuns(crewPayload) {
    const payload = crewPayload !== undefined ? crewPayload : state.latestCrew;
    return payload && Array.isArray(payload.standalone_runs) ? payload.standalone_runs : [];
  }

  function renderOverviewTabCrewPill(crewPayload) {
    if (!els.tabStatusOverview) {
      return;
    }
    const maxSlots = getMaxConcurrentCrews();
    const liveRuns = getLiveCrewRuns();
    const standaloneRuns = getStandaloneAgentRuns(crewPayload);
    if (liveRuns.length === 0 && standaloneRuns.length === 0) {
      els.tabStatusOverview.textContent = "";
      els.tabStatusOverview.className = "badge badge-info tab-badge is-live-running hidden";
      els.tabStatusOverview.setAttribute("aria-hidden", "true");
      setCustomTooltip(els.tabStatusOverview, null);
      return;
    }
    if (liveRuns.length > 0 && standaloneRuns.length > 0) {
      els.tabStatusOverview.textContent = `${liveRuns.length}/${maxSlots} +${standaloneRuns.length}`;
    } else if (liveRuns.length > 0) {
      els.tabStatusOverview.textContent = `${liveRuns.length}/${maxSlots}`;
    } else {
      els.tabStatusOverview.textContent = `${standaloneRuns.length} Agent`;
    }
    els.tabStatusOverview.className = "badge badge-info tab-badge is-live-running";
    els.tabStatusOverview.setAttribute("aria-hidden", "false");
    const tipLines = liveRuns.map((run, idx) => {
      const slot = (run.crew_id && run.crew_id.trim()) || `Crew ${idx + 1}`;
      const stage = formatCrewLiveActorLabel(run);
      return [slot, run.ticket_key, stage].filter(Boolean).join(" · ");
    });
    for (const sRun of standaloneRuns) {
      tipLines.push(
        ["Standalone", sRun.agent_label || sRun.agent_type, sRun.project]
          .filter(Boolean)
          .join(" · ")
      );
    }
    setCustomTooltip(
      els.tabStatusOverview,
      tipLines.join("\n"),
      `${liveRuns.length} of ${maxSlots} active crews, ${standaloneRuns.length} standalone`
    );
  }

  function renderActiveCrewsNotices(crewPayload) {
    const payload = crewPayload !== undefined ? crewPayload : state.latestCrew;
    const hasCrewError = Boolean(
      payload && (payload.error || (payload.status && payload.status !== "ok"))
    );
    const crewMessage = hasCrewError
      ? payload.error || "Crew status collector is degraded."
      : null;
    const crewUnavailable = Boolean(payload && payload.status === "unavailable");
    const autopilotMessage =
      typeof state.autopilotError === "string" && state.autopilotError.trim()
        ? state.autopilotError.trim()
        : null;

    let combinedMessage = null;
    let isDanger = false;
    if (crewMessage && autopilotMessage) {
      combinedMessage = `${crewMessage} · Autopilot: ${autopilotMessage}`;
      isDanger = true;
    } else if (autopilotMessage) {
      combinedMessage = autopilotMessage;
      isDanger = true;
    } else if (crewMessage) {
      combinedMessage = crewMessage;
      isDanger = crewUnavailable;
    }

    const targets = [
      { node: els.overviewActiveCrewsNotice, extraClass: "overview-active-crews-alert" },
      { node: els.bossActiveCrewsNotice, extraClass: "boss-active-crews-alert" },
    ];
    for (const { node, extraClass } of targets) {
      if (!node) {
        continue;
      }
      setNotice(node, combinedMessage, isDanger);
      node.classList.add(extraClass);
      node.setAttribute("role", autopilotMessage ? "alert" : "status");
    }
  }

  function clearAutopilotTriggeredTimer() {
    if (state.autopilotTriggeredTimerId !== null) {
      window.clearTimeout(state.autopilotTriggeredTimerId);
      state.autopilotTriggeredTimerId = null;
    }
    state.autopilotTriggeredFeedback = false;
  }

  function formatAutopilotTimeHHMM(isoString) {
    if (!isoString || typeof isoString !== "string") {
      return null;
    }
    const parsed = new Date(isoString);
    if (Number.isNaN(parsed.getTime())) {
      return null;
    }
    const hh = String(parsed.getHours()).padStart(2, "0");
    const mm = String(parsed.getMinutes()).padStart(2, "0");
    return `${hh}:${mm}`;
  }

  function buildAutopilotMetaTooltip(status) {
    if (!status) {
      return "Checking Autopilot status…";
    }
    const isPaused = Boolean(status.paused || !status.enabled);
    const isSweeping = Boolean(status.sweep_running);
    let stateLine = "State: Active";
    if (isPaused && isSweeping) {
      stateLine = "State: Paused (finishing active sweep)";
    } else if (isPaused) {
      stateLine = "State: Paused";
    } else if (isSweeping) {
      stateLine = "State: Sweeping";
    }

    const nextLine = status.next_run_at
      ? `Next sweep: ${formatTimestamp(status.next_run_at)}`
      : status.timer_active
        ? "Next sweep: Not scheduled"
        : "Next sweep: Timer inactive";
    const lastLine = status.last_run_at
      ? `Last sweep: ${formatTimestamp(status.last_run_at)}`
      : "Last sweep: None recorded";
    const timerLine = `Timer unit: ${status.timer_active ? "active" : "inactive"}`;
    const noteLine = "Pausing suppresses future sweeps without stopping running crews.";

    return [stateLine, nextLine, lastLine, timerLine, noteLine].join("\n");
  }

  function getAutopilotClusters() {
    return [
      {
        scope: "overview",
        controls: els.overviewAutopilotControls,
        toggleWrap: els.overviewAutopilotToggleWrap,
        dot: els.overviewAutopilotDot,
        label: els.overviewAutopilotLabel,
        switchEl: els.overviewAutopilotSwitch,
        meta: els.overviewAutopilotMeta,
        sweepWrap: els.overviewAutopilotSweepWrap,
        sweepBtn: els.overviewAutopilotSweepBtn,
      },
      {
        scope: "boss",
        controls: els.bossAutopilotControls,
        toggleWrap: els.bossAutopilotToggleWrap,
        dot: els.bossAutopilotDot,
        label: els.bossAutopilotLabel,
        switchEl: els.bossAutopilotSwitch,
        meta: els.bossAutopilotMeta,
        sweepWrap: els.bossAutopilotSweepWrap,
        sweepBtn: els.bossAutopilotSweepBtn,
      },
    ];
  }

  function computeAutopilotViewModel(status) {
    if (!status) {
      return {
        stateKey: "loading",
        switchChecked: false,
        switchDisabled: true,
        isBusy: false,
        dotClass: "is-paused",
        labelText: "Autopilot · Checking…",
        metaText: "Checking…",
        metaTooltip: "Checking Autopilot schedule…",
        toggleTooltip: "Pausing suppresses future sweeps without stopping running crews",
        sweepDisabled: true,
        sweepText: "Sweep Now",
        sweepTooltip: "Checking Autopilot status…",
      };
    }

    const isPaused = Boolean(status.paused || !status.enabled);
    const isSweeping = Boolean(status.sweep_running);
    const nextHHMM = formatAutopilotTimeHHMM(status.next_run_at);
    const metaTooltip = buildAutopilotMetaTooltip(status);

    let stateKey = "active";
    let switchChecked = !isPaused;
    let switchDisabled = false;
    let dotClass = "is-active";
    let labelText = "Autopilot · Active";
    let metaText = nextHHMM
      ? `Next ${nextHHMM}`
      : status.timer_active
        ? "Timer active"
        : "Timer off";
    let toggleTooltip = "Pause future Autopilot sweeps (running crews continue)";
    let sweepDisabled = false;
    let sweepText = "Sweep Now";
    let sweepTooltip = "Trigger an immediate Autopilot sweep";

    if (state.autopilotBusy && state.autopilotBusyAction === "toggle") {
      switchChecked =
        state.autopilotPendingEnabled !== null
          ? Boolean(state.autopilotPendingEnabled)
          : Boolean(status.enabled);
      switchDisabled = true;
      stateKey = isPaused ? "paused" : isSweeping ? "sweeping" : "active";
      dotClass = isPaused ? "is-paused" : isSweeping ? "is-sweeping" : "is-active";
      labelText = isPaused
        ? "Autopilot · Paused"
        : isSweeping
          ? "Autopilot · Sweeping"
          : "Autopilot · Active";
      metaText = "Updating…";
      toggleTooltip = "Updating Autopilot state…";
      sweepDisabled = true;
      sweepText = "Sweep Now";
      sweepTooltip = "Updating Autopilot state…";
    } else if (state.autopilotBusy && state.autopilotBusyAction === "trigger") {
      switchChecked = Boolean(status.enabled);
      switchDisabled = true;
      stateKey = "triggering";
      dotClass = "is-sweeping";
      labelText = "Autopilot · Active";
      metaText = "Triggering…";
      toggleTooltip = "Triggering Autopilot sweep…";
      sweepDisabled = true;
      sweepText = "Triggering…";
      sweepTooltip = "Triggering Autopilot sweep…";
    } else if (isPaused) {
      stateKey = "paused";
      switchChecked = false;
      dotClass = "is-paused";
      labelText = "Autopilot · Paused";
      metaText = isSweeping ? "Finishing sweep…" : "Sweeps paused";
      toggleTooltip = "Resume scheduled Autopilot sweeps";
      sweepDisabled = true;
      sweepText = "Sweep Now";
      sweepTooltip = isSweeping
        ? "Autopilot is paused while the active sweep finishes"
        : "Resume Autopilot to trigger a sweep";
    } else if (isSweeping) {
      stateKey = "sweeping";
      switchChecked = true;
      dotClass = "is-sweeping";
      labelText = "Autopilot · Sweeping";
      metaText = nextHHMM ? `Next ${nextHHMM}` : "In progress";
      toggleTooltip = "Pause future Autopilot sweeps (current sweep will finish)";
      sweepDisabled = true;
      sweepText = "Sweep Now";
      sweepTooltip = "Sweep already in progress";
    } else if (state.autopilotTriggeredFeedback) {
      stateKey = "active";
      switchChecked = true;
      dotClass = "is-sweeping";
      labelText = "Autopilot · Active";
      metaText = "Triggered";
      sweepDisabled = false;
      sweepText = "Sweep Now";
      sweepTooltip = "Trigger an immediate Autopilot sweep";
    }

    return {
      stateKey,
      switchChecked,
      switchDisabled,
      isBusy: Boolean(state.autopilotBusy),
      dotClass,
      labelText,
      metaText,
      metaTooltip,
      toggleTooltip,
      sweepDisabled,
      sweepText,
      sweepTooltip,
    };
  }

  function renderAutopilotControls(autopilotPayload) {
    const status = autopilotPayload !== undefined ? autopilotPayload : state.latestAutopilot;
    const vm = computeAutopilotViewModel(status);

    for (const cluster of getAutopilotClusters()) {
      if (cluster.controls) {
        if (cluster.controls.dataset) {
          cluster.controls.dataset.autopilotState = vm.stateKey;
        }
        cluster.controls.setAttribute("data-autopilot-state", vm.stateKey);
      }
      if (cluster.toggleWrap) {
        cluster.toggleWrap.classList.toggle("is-paused", !vm.switchChecked);
        cluster.toggleWrap.classList.toggle("is-busy", vm.isBusy);
        cluster.toggleWrap.setAttribute("aria-busy", vm.isBusy ? "true" : "false");
        setCustomTooltip(cluster.toggleWrap, vm.toggleTooltip);
      }
      if (cluster.dot) {
        cluster.dot.className = `autopilot-dot ${vm.dotClass}`;
      }
      if (cluster.label) {
        cluster.label.textContent = vm.labelText;
      }
      if (cluster.switchEl) {
        cluster.switchEl.checked = vm.switchChecked;
        cluster.switchEl.disabled = vm.switchDisabled;
        cluster.switchEl.setAttribute("aria-checked", vm.switchChecked ? "true" : "false");
        cluster.switchEl.setAttribute(
          "aria-label",
          vm.switchChecked ? "Pause Autopilot sweeps" : "Resume Autopilot sweeps"
        );
      }
      if (cluster.meta) {
        cluster.meta.textContent = vm.metaText;
        setCustomTooltip(cluster.meta, vm.metaTooltip);
      }
      if (cluster.sweepBtn) {
        cluster.sweepBtn.textContent = vm.sweepText;
        cluster.sweepBtn.disabled = vm.sweepDisabled;
        cluster.sweepBtn.setAttribute("aria-disabled", vm.sweepDisabled ? "true" : "false");
        if (vm.sweepDisabled) {
          setCustomTooltip(cluster.sweepBtn, null);
        } else {
          setCustomTooltip(cluster.sweepBtn, vm.sweepTooltip);
        }
      }
      if (cluster.sweepWrap) {
        cluster.sweepWrap.classList.toggle("is-disabled", vm.sweepDisabled);
        if (vm.sweepDisabled) {
          setCustomTooltip(cluster.sweepWrap, vm.sweepTooltip);
        } else {
          setCustomTooltip(cluster.sweepWrap, null);
        }
      }
    }
  }

  async function extractApiErrorMessage(response, fallbackMessage) {
    try {
      const payload = await response.json();
      if (payload && typeof payload.detail === "string" && payload.detail.trim()) {
        return payload.detail.trim();
      }
    } catch {
      // Ignore non-JSON error body
    }
    return `${fallbackMessage} (HTTP ${response.status})`;
  }

  async function handleAutopilotToggle(desiredEnabled) {
    if (state.autopilotBusy || !state.latestAutopilot) {
      renderAutopilotControls(state.latestAutopilot);
      return;
    }
    const targetEnabled = Boolean(desiredEnabled);
    clearAutopilotTriggeredTimer();
    state.autopilotMutationSeq += 1;
    state.autopilotBusy = true;
    state.autopilotBusyAction = "toggle";
    state.autopilotPendingEnabled = targetEnabled;
    state.autopilotError = null;
    renderAutopilotControls(state.latestAutopilot);
    renderActiveCrewsNotices();

    try {
      const response = await fetch("/api/autopilot", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({ enabled: targetEnabled }),
      });
      if (!response.ok) {
        const errDetail = await extractApiErrorMessage(
          response,
          targetEnabled ? "Failed to resume Autopilot" : "Failed to pause Autopilot"
        );
        throw new Error(errDetail);
      }
      const updated = await response.json();
      state.latestAutopilot = updated;
      state.autopilotError = null;
    } catch (err) {
      state.autopilotError =
        err instanceof Error ? err.message : "Failed to update Autopilot state";
    } finally {
      state.autopilotMutationSeq += 1;
      state.autopilotBusy = false;
      state.autopilotBusyAction = null;
      state.autopilotPendingEnabled = null;
      renderAutopilotControls(state.latestAutopilot);
      renderActiveCrewsNotices();
    }
  }

  async function handleAutopilotTrigger() {
    if (
      state.autopilotBusy ||
      !state.latestAutopilot ||
      state.latestAutopilot.paused ||
      !state.latestAutopilot.enabled ||
      state.latestAutopilot.sweep_running
    ) {
      return;
    }

    clearAutopilotTriggeredTimer();
    state.autopilotMutationSeq += 1;
    state.autopilotBusy = true;
    state.autopilotBusyAction = "trigger";
    state.autopilotError = null;
    renderAutopilotControls(state.latestAutopilot);
    renderActiveCrewsNotices();

    try {
      const response = await fetch("/api/autopilot/trigger", {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) {
        const errDetail = await extractApiErrorMessage(
          response,
          "Failed to trigger Autopilot sweep"
        );
        throw new Error(errDetail);
      }
      const updated = await response.json();
      state.latestAutopilot = updated;
      state.autopilotError = null;
      if (!updated.sweep_running && updated.enabled && !updated.paused) {
        state.autopilotTriggeredFeedback = true;
        state.autopilotTriggeredTimerId = window.setTimeout(() => {
          state.autopilotTriggeredTimerId = null;
          state.autopilotTriggeredFeedback = false;
          renderAutopilotControls(state.latestAutopilot);
        }, 4000);
      }
    } catch (err) {
      state.autopilotError =
        err instanceof Error ? err.message : "Failed to trigger Autopilot sweep";
    } finally {
      state.autopilotMutationSeq += 1;
      state.autopilotBusy = false;
      state.autopilotBusyAction = null;
      renderAutopilotControls(state.latestAutopilot);
      renderActiveCrewsNotices();
    }
  }

  function renderOverviewActiveCrews(crewPayload) {
    if (!els.overviewActiveCrews || !els.overviewActiveCrewsGrid) {
      return;
    }
    const payload = crewPayload || state.latestCrew;
    const maxSlots = getMaxConcurrentCrews();
    const liveRuns = getLiveCrewRuns();

    const standaloneRuns = getStandaloneAgentRuns(payload);
    if (els.overviewActiveCrewsBadge) {
      if (liveRuns.length === 0 && standaloneRuns.length === 0) {
        els.overviewActiveCrewsBadge.textContent = "Idle";
        els.overviewActiveCrewsBadge.className = "badge badge-neutral";
      } else if (liveRuns.length === 0) {
        els.overviewActiveCrewsBadge.textContent =
          standaloneRuns.length === 1
            ? "1 Standalone"
            : `${standaloneRuns.length} Standalone`;
        els.overviewActiveCrewsBadge.className = "badge badge-info is-live-running";
      } else if (standaloneRuns.length > 0) {
        els.overviewActiveCrewsBadge.textContent = `${liveRuns.length} / ${maxSlots} · +${standaloneRuns.length} Standalone`;
        els.overviewActiveCrewsBadge.className = "badge badge-info is-live-running";
      } else {
        els.overviewActiveCrewsBadge.textContent = `${liveRuns.length} / ${maxSlots} Active`;
        els.overviewActiveCrewsBadge.className = "badge badge-info is-live-running";
      }
    }

    if (els.overviewStandaloneAgents) {
      if (standaloneRuns.length === 0) {
        els.overviewStandaloneAgents.classList.add("hidden");
        clearNode(els.overviewStandaloneAgents);
      } else {
        const sNodes = standaloneRuns.map((sRun) => {
          const card = el("div", "overview-standalone-card");
          const left = el("div", "overview-standalone-left");
          left.appendChild(el("span", "badge badge-info is-live-running", "Standalone"));
          left.appendChild(
            el("span", "overview-standalone-title", sRun.agent_label || "Standalone Agent")
          );
          if (sRun.project) {
            left.appendChild(el("span", "overview-standalone-project mono", sRun.project));
          }
          const metaBits = [];
          if (sRun.summary) metaBits.push(sRun.summary);
          if (sRun.pid) metaBits.push(`PID ${sRun.pid}`);
          if (sRun.started_at) {
            const elapsedSec = Math.max(
              0,
              Math.floor((Date.now() - Date.parse(sRun.started_at)) / 1000)
            );
            if (Number.isFinite(elapsedSec)) {
              const mins = Math.floor(elapsedSec / 60);
              const secs = elapsedSec % 60;
              metaBits.push(mins > 0 ? `${mins}m ${secs}s` : `${secs}s`);
            }
          }
          if (metaBits.length > 0) {
            left.appendChild(el("span", "overview-standalone-meta mono", metaBits.join(" · ")));
          }
          card.appendChild(left);

          const right = el("div", "overview-standalone-right");
          if (sRun.project && sRun.project !== "workspace") {
            const openBtn = el("button", "btn-ghost sec-finding-btn", "Open Project →");
            openBtn.type = "button";
            openBtn.addEventListener("click", () => {
              if (typeof openProjectOverviewModal === "function") {
                openProjectOverviewModal(sRun.project, openBtn);
              }
            });
            right.appendChild(openBtn);
          }
          card.appendChild(right);
          return card;
        });
        els.overviewStandaloneAgents.classList.remove("hidden");
        replaceNodeChildren(els.overviewStandaloneAgents, ...sNodes);
      }
    }

    renderActiveCrewsNotices(payload);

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
    const gridFrag =
      typeof document.createDocumentFragment === "function"
        ? document.createDocumentFragment()
        : null;
    const gridCards = [];
    const appendCard = (card) => {
      if (gridFrag) {
        gridFrag.appendChild(card);
      } else {
        gridCards.push(card);
      }
    };

    if (liveRuns.length > 2) {
      liveRuns.forEach((run, idx) => {
        appendCard(buildActiveCrewSlotCard(run, `Crew ${idx + 1}`, { context: "overview" }));
      });
      if (gridFrag) {
        swapChildren(els.overviewActiveCrewsGrid, gridFrag);
      } else {
        swapChildren(els.overviewActiveCrewsGrid, ...gridCards);
      }
      return;
    }

    const pinnedSlots = [null, null];
    const unpinnedRuns = [];
    for (const run of liveRuns) {
      const slotNum = crewSlotSortKey(run.crew_id);
      if (slotNum === 1 && !pinnedSlots[0]) {
        pinnedSlots[0] = run;
      } else if (slotNum === 2 && !pinnedSlots[1]) {
        pinnedSlots[1] = run;
      } else {
        unpinnedRuns.push(run);
      }
    }
    for (const run of unpinnedRuns) {
      const openIdx = pinnedSlots.findIndex((item) => item === null);
      if (openIdx !== -1) {
        pinnedSlots[openIdx] = run;
      }
    }

    pinnedSlots.forEach((run, idx) => {
      const slotLabel = `Crew ${idx + 1}`;
      if (run) {
        appendCard(buildActiveCrewSlotCard(run, slotLabel, { context: "overview" }));
      } else {
        appendCard(buildOverviewIdleCrewSlotCard(slotLabel));
      }
    });
    if (gridFrag) {
      swapChildren(els.overviewActiveCrewsGrid, gridFrag);
    } else {
      swapChildren(els.overviewActiveCrewsGrid, ...gridCards);
    }
  }

  function ensureBossActiveCrewsStructure() {
    if (!els.bossActiveCrews) {
      return false;
    }
    const hasAttachedGrid = Boolean(
      els.bossActiveCrewsGrid && els.bossActiveCrewsGrid.parentNode === els.bossActiveCrews
    );
    if (hasAttachedGrid) {
      return true;
    }
    if (els.bossActiveCrews.children && els.bossActiveCrews.children.length > 0 && els.bossActiveCrewsGrid) {
      return true;
    }

    // Populate persistent structure once for minimal DOM test harnesses where #boss-active-crews starts empty.
    const header = el("div", "boss-active-crews-header");
    const left = el("div", "boss-active-crews-header-left active-crews-header-left");

    const dot = els.bossActiveCrewsDot || el("span", "boss-active-crews-dot");
    dot.id = "boss-active-crews-dot";
    dot.className = "boss-active-crews-dot";
    dot.setAttribute("aria-hidden", "true");
    els.bossActiveCrewsDot = dot;
    left.appendChild(dot);

    const title = el("h2", "boss-active-crews-title", "Active Crews");
    title.id = "boss-active-crews-title";
    left.appendChild(title);

    const summary = els.bossActiveCrewsSummary || el("span", "panel-meta mono");
    summary.id = "boss-active-crews-summary";
    summary.className = "panel-meta mono";
    els.bossActiveCrewsSummary = summary;
    left.appendChild(summary);

    const badge = els.bossActiveCrewsBadge || el("span", "badge badge-neutral");
    badge.id = "boss-active-crews-badge";
    badge.className = "badge badge-neutral";
    els.bossActiveCrewsBadge = badge;
    left.appendChild(badge);

    header.appendChild(left);
    if (els.bossAutopilotControls && !els.bossAutopilotControls.parentNode) {
      header.appendChild(els.bossAutopilotControls);
    }
    els.bossActiveCrews.appendChild(header);

    const notice = els.bossActiveCrewsNotice || el("div", "alert-banner boss-active-crews-alert hidden");
    notice.id = "boss-active-crews-notice";
    notice.className = "alert-banner boss-active-crews-alert hidden";
    notice.setAttribute("role", "status");
    els.bossActiveCrewsNotice = notice;
    els.bossActiveCrews.appendChild(notice);

    const grid = els.bossActiveCrewsGrid || el("div", "boss-active-crews-grid hidden");
    grid.id = "boss-active-crews-grid";
    grid.className = "boss-active-crews-grid hidden";
    els.bossActiveCrewsGrid = grid;
    els.bossActiveCrews.appendChild(grid);

    return true;
  }

  function renderBossActiveCrews(crewPayload) {
    if (!ensureBossActiveCrewsStructure()) {
      return;
    }
    const payload = crewPayload || state.latestCrew;
    const maxSlots = getMaxConcurrentCrews();
    const liveRuns = getLiveCrewRuns();

    if (liveRuns.length === 0) {
      els.bossActiveCrews.classList.add("is-idle");
      if (els.bossActiveCrewsDot) {
        els.bossActiveCrewsDot.classList.remove("hidden");
      }
      if (els.bossActiveCrewsSummary) {
        els.bossActiveCrewsSummary.textContent = `0/${maxSlots} slots running`;
      }
      if (els.bossActiveCrewsBadge) {
        els.bossActiveCrewsBadge.textContent = "Ready";
        els.bossActiveCrewsBadge.className = "badge badge-neutral";
      }
      if (els.bossActiveCrewsGrid) {
        if (typeof replaceNodeChildren === "function") {
          replaceNodeChildren(els.bossActiveCrewsGrid);
        } else {
          clearNode(els.bossActiveCrewsGrid);
        }
        els.bossActiveCrewsGrid.classList.add("hidden");
      }
    } else {
      els.bossActiveCrews.classList.remove("is-idle");
      if (els.bossActiveCrewsDot) {
        els.bossActiveCrewsDot.classList.add("hidden");
      }
      if (els.bossActiveCrewsSummary) {
        els.bossActiveCrewsSummary.textContent = `${liveRuns.length}/${maxSlots} running`;
      }
      if (els.bossActiveCrewsBadge) {
        if (liveRuns.length >= maxSlots) {
          els.bossActiveCrewsBadge.textContent = `${liveRuns.length}/${maxSlots} busy`;
          els.bossActiveCrewsBadge.className = "badge badge-warn";
        } else {
          els.bossActiveCrewsBadge.textContent = `${maxSlots - liveRuns.length} slot open`;
          els.bossActiveCrewsBadge.className = "panel-meta mono";
        }
      }

      if (els.bossActiveCrewsGrid) {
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
        const bossGridFrag =
          typeof document.createDocumentFragment === "function"
            ? document.createDocumentFragment()
            : null;
        const bossGridCards = [];
        const addBossCard = (card) => {
          if (bossGridFrag) {
            bossGridFrag.appendChild(card);
          } else {
            bossGridCards.push(card);
          }
        };
        if (liveRuns.length === 1 && maxSlots >= 2) {
          const onlyRun = liveRuns[0];
          const isSlot2 =
            typeof onlyRun.crew_id === "string" && onlyRun.crew_id.trim().toLowerCase() === "crew 2";
          if (isSlot2) {
            addBossCard(buildOpenCrewSlotCard("Crew 1"));
            addBossCard(buildActiveCrewSlotCard(onlyRun, "Crew 2"));
          } else {
            addBossCard(buildActiveCrewSlotCard(onlyRun, "Crew 1"));
            addBossCard(buildOpenCrewSlotCard("Crew 2"));
          }
        } else {
          liveRuns.forEach((run, idx) => {
            addBossCard(buildActiveCrewSlotCard(run, `Crew ${idx + 1}`));
          });
        }
        els.bossActiveCrewsGrid.classList.remove("hidden");
        if (bossGridFrag) {
          swapChildren(els.bossActiveCrewsGrid, bossGridFrag);
        } else {
          swapChildren(els.bossActiveCrewsGrid, ...bossGridCards);
        }
      }
    }

    renderActiveCrewsNotices(payload);
  }

  function renderCrewRuns(crewPayload) {
    if (!crewPayload) {
      return;
    }
    state.latestCrew = crewPayload;
    clearReopenedSuppressionForRunningCrews(crewPayload);
    pruneAllStaleLaunchNotices();
    renderOverviewActiveCrews(crewPayload);
    renderOverviewTabCrewPill(crewPayload);
    renderBossActiveCrews(crewPayload);
    if (state.latestTickets) {
      renderBossTicketList(state.latestTickets);
    }
    if (
      state.selectedBossTicketDetail &&
      String(state.selectedBossTicketDetail.id) === String(state.selectedBossTicketId)
    ) {
      renderBossCrewControls(state.selectedBossTicketDetail);
    }
    syncCrewElapsedTicker();
  }

  const IGNORED_TICKET_STATUS_KEYS = new Set([
    "__proto__",
    "prototype",
    "constructor",
    "tostring",
    "valueof",
    "hasownproperty",
    "isprototypeof",
    "propertyisenumerable",
    "tolocalestring",
  ]);

  const CANONICAL_SUMMARY_LABEL_TO_KEY = Object.assign(Object.create(null), {
    open: "open",
    "in progress": "in_progress",
    "in review": "in_review",
    blocked: "blocked",
    done: "done",
  });

  function isIgnoredTicketStatusKey(rawKey) {
    if (rawKey === null || rawKey === undefined) {
      return true;
    }
    const trimmed = String(rawKey).trim();
    if (!trimmed) {
      return true;
    }
    const lower = trimmed.toLowerCase();
    return (
      IGNORED_TICKET_STATUS_KEYS.has(lower) ||
      Object.prototype.hasOwnProperty.call(Object.prototype, trimmed) ||
      Object.prototype.hasOwnProperty.call(Object.prototype, lower)
    );
  }

  function sanitizeSummaryCount(value) {
    if (value === null || value === undefined || typeof value === "boolean") {
      return 0;
    }
    if (typeof value === "string" && value.trim() === "") {
      return 0;
    }
    if (typeof value === "object" || typeof value === "symbol") {
      return 0;
    }
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) {
      return 0;
    }
    return Math.max(0, Math.trunc(numeric));
  }

  function parseOptionalSummaryTotal(value) {
    if (value === null || value === undefined || typeof value === "boolean") {
      return null;
    }
    if (typeof value === "string" && value.trim() === "") {
      return null;
    }
    if (typeof value === "object" || typeof value === "symbol") {
      return null;
    }
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) {
      return null;
    }
    return Math.max(0, Math.trunc(numeric));
  }

  function humanizeSummaryStatusKey(statusKey) {
    return String(statusKey || "")
      .trim()
      .toLowerCase()
      .replace(/[_\-\s]+/g, " ")
      .trim();
  }

  function formatBossTicketsSummary(ticketsPayload) {
    const payload =
      ticketsPayload !== null &&
      ticketsPayload !== undefined &&
      typeof ticketsPayload === "object"
        ? ticketsPayload
        : null;
    const hasByStatusObject =
      payload !== null &&
      payload.by_status !== null &&
      typeof payload.by_status === "object" &&
      !Array.isArray(payload.by_status);
    const rawByStatus = hasByStatusObject
      ? payload.by_status
      : payload !== null && Array.isArray(payload.tickets)
        ? recomputeTicketsByStatus(payload.tickets)
        : Object.create(null);

    const canonicalCounts = Object.assign(Object.create(null), {
      open: 0,
      in_progress: 0,
      in_review: 0,
      blocked: 0,
      done: 0,
    });
    const unknownBuckets = new Map();
    let unnamedCount = 0;

    for (const rawKey of Object.keys(rawByStatus)) {
      if (isIgnoredTicketStatusKey(rawKey)) {
        continue;
      }
      const count = sanitizeSummaryCount(rawByStatus[rawKey]);
      const normalizedKey = String(rawKey).trim().toLowerCase();
      if (Object.prototype.hasOwnProperty.call(canonicalCounts, normalizedKey)) {
        canonicalCounts[normalizedKey] += count;
        continue;
      }
      if (count <= 0) {
        continue;
      }
      const humanizedLabel = humanizeSummaryStatusKey(normalizedKey);
      if (!humanizedLabel) {
        unnamedCount += count;
        continue;
      }
      const mappedCanonical = CANONICAL_SUMMARY_LABEL_TO_KEY[humanizedLabel];
      if (mappedCanonical) {
        canonicalCounts[mappedCanonical] += count;
        continue;
      }
      const existing = unknownBuckets.get(normalizedKey);
      if (existing) {
        existing.count += count;
      } else {
        unknownBuckets.set(normalizedKey, {
          key: normalizedKey,
          label: humanizedLabel,
          count,
        });
      }
    }

    let bucketSum =
      canonicalCounts.open +
      canonicalCounts.in_progress +
      canonicalCounts.in_review +
      canonicalCounts.blocked +
      canonicalCounts.done +
      unnamedCount;
    for (const entry of unknownBuckets.values()) {
      bucketSum += entry.count;
    }

    const reportedTotal =
      payload !== null ? parseOptionalSummaryTotal(payload.total) : null;
    let effectiveTotal = bucketSum;
    let unaccounted = unnamedCount;
    if (reportedTotal !== null && reportedTotal > bucketSum) {
      unaccounted += reportedTotal - bucketSum;
      effectiveTotal = reportedTotal;
    }

    const sortedUnknowns = Array.from(unknownBuckets.values()).sort((a, b) =>
      a.key < b.key ? -1 : a.key > b.key ? 1 : 0
    );

    if (unaccounted > 0) {
      const existingOther = sortedUnknowns.find((entry) => entry.label === "other");
      if (existingOther) {
        existingOther.count += unaccounted;
        unaccounted = 0;
      }
    }

    const segments = [
      `${effectiveTotal} ${effectiveTotal === 1 ? "ticket" : "tickets"}`,
      `${canonicalCounts.open} open`,
    ];

    if (canonicalCounts.in_progress > 0) {
      segments.push(`${canonicalCounts.in_progress} in progress`);
    }
    if (canonicalCounts.in_review > 0) {
      segments.push(`${canonicalCounts.in_review} in review`);
    }
    if (canonicalCounts.blocked > 0) {
      segments.push(`${canonicalCounts.blocked} blocked`);
    }
    for (const entry of sortedUnknowns) {
      if (entry.count > 0) {
        segments.push(`${entry.count} ${entry.label}`);
      }
    }
    if (unaccounted > 0) {
      segments.push(`${unaccounted} other`);
    }
    segments.push(`${canonicalCounts.done} done`);

    return segments.join(" · ");
  }

  function recomputeTicketsByStatus(tickets) {
    const byStatus = Object.create(null);
    for (const statusKey of CANONICAL_TICKET_STATUSES) {
      byStatus[statusKey] = 0;
    }
    for (const ticket of tickets) {
      const statusKey = String((ticket && ticket.status) || "").trim().toLowerCase();
      if (!statusKey || isIgnoredTicketStatusKey(statusKey)) {
        continue;
      }
      byStatus[statusKey] = (byStatus[statusKey] || 0) + 1;
    }
    return byStatus;
  }

  function applyUpdatedTicketToOverview(updatedDetail) {
    if (!state.latestTickets || !Array.isArray(state.latestTickets.tickets) || !updatedDetail) {
      return;
    }
    state.bossTicketsOverviewSeq += 1;
    const targetId = String(updatedDetail.id);
    const updatedTickets = state.latestTickets.tickets.map((ticket) => {
      if (String(ticket.id) !== targetId) {
        return ticket;
      }
      return {
        ...ticket,
        status: updatedDetail.status,
        updated_at: updatedDetail.updated_at || ticket.updated_at,
        branch: updatedDetail.branch !== undefined ? updatedDetail.branch : ticket.branch,
        commit_hash:
          updatedDetail.commit_hash !== undefined ? updatedDetail.commit_hash : ticket.commit_hash,
      };
    });
    const byStatus = recomputeTicketsByStatus(updatedTickets);
    state.latestTickets = {
      ...state.latestTickets,
      total: updatedTickets.length,
      by_status: byStatus,
      tickets: updatedTickets,
    };
    if (els.bossTicketsSummary) {
      const nextSummary = formatBossTicketsSummary(state.latestTickets);
      if (els.bossTicketsSummary.textContent !== nextSummary) {
        els.bossTicketsSummary.textContent = nextSummary;
      }
    }
    renderBossTicketList(state.latestTickets);
    if (state.latestTelemetry) {
      renderOverviewTelemetryKpis(state.latestTelemetry);
    }
  }

  async function refreshTicketsOverviewOnly() {
    state.bossTicketsOverviewSeq += 1;
    const overviewSeq = state.bossTicketsOverviewSeq;
    try {
      const response = await fetch("/api/tickets", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        return;
      }
      const ticketsPayload = await response.json();
      if (overviewSeq !== state.bossTicketsOverviewSeq) {
        return;
      }
      if (!ticketsPayload || ticketsPayload.status !== "ok") {
        return;
      }
      state.latestTickets = ticketsPayload;
      if (els.bossTicketsStatusBadge) {
        const statusInfo = collectorStatusMeta(ticketsPayload.status);
        setBadge(els.bossTicketsStatusBadge, statusInfo.label, statusInfo.variant);
      }
      if (els.bossTicketsSummary) {
        const nextSummary = formatBossTicketsSummary(ticketsPayload);
        if (els.bossTicketsSummary.textContent !== nextSummary) {
          els.bossTicketsSummary.textContent = nextSummary;
        }
      }
      renderBossTicketList(ticketsPayload);
      pruneAllStaleLaunchNotices();
      if (state.latestTelemetry) {
        renderOverviewTelemetryKpis(state.latestTelemetry);
      }
    } catch {
      // Keep the already-applied local reopen state if background sync fails.
    }
  }

  async function handleReopenTicketClick() {
    if (
      !state.selectedBossTicketDetail ||
      String(state.selectedBossTicketDetail.id) !== String(state.selectedBossTicketId)
    ) {
      return;
    }
    const detail = state.selectedBossTicketDetail;
    const ticketIdKey = String(detail.id);
    const ticketKey = detail.ticket_key || `#${ticketIdKey}`;
    if (!isTicketStatusReopenable(detail.status)) {
      return;
    }
    if (
      state.bossReopeningTicketIds.has(ticketIdKey) ||
      state.bossLaunchingTicketIds.has(ticketIdKey)
    ) {
      return;
    }
    const currentRun = getEffectiveTicketRun(detail);
    if (currentRun && currentRun.status === "running") {
      return;
    }

    const priorRawRun = findLatestCrewRunForTicket(detail);
    const priorTerminalFingerprint =
      priorRawRun && priorRawRun.status !== "running"
        ? buildCrewRunFingerprint(priorRawRun)
        : null;

    const startedWithReopenFocus = Boolean(
      els.bossReopenTicketBtn && document.activeElement === els.bossReopenTicketBtn
    );

    if (state.bossRerunDoneConfirmTicketId === ticketIdKey) {
      state.bossRerunDoneConfirmTicketId = null;
    }
    delete state.bossDismissedFrictionRuns[ticketIdKey];
    state.bossReopeningTicketIds.add(ticketIdKey);
    clearBossCrewNotice(ticketIdKey);
    renderBossCrewControls(detail);

    try {
      const response = await fetch(
        `/api/tickets/${encodeURIComponent(ticketIdKey)}/status`,
        {
          method: "PATCH",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
          },
          body: JSON.stringify({ status: "open" }),
        }
      );
      let body = null;
      try {
        body = await response.json();
      } catch {
        body = null;
      }
      if (!response.ok) {
        const errMsg =
          body && typeof body.detail === "string"
            ? body.detail
            : `Failed to reopen ticket (HTTP ${response.status})`;
        throw new Error(errMsg);
      }

      const updatedDetail =
        body && typeof body === "object"
          ? body
          : { ...detail, status: "open" };

      state.bossReopeningTicketIds.delete(ticketIdKey);

      const latestRawRun = findLatestCrewRunForTicket(updatedDetail);
      const latestTerminalFingerprint =
        latestRawRun && latestRawRun.status !== "running"
          ? buildCrewRunFingerprint(latestRawRun)
          : priorTerminalFingerprint;
      if (latestTerminalFingerprint) {
        state.bossReopenedSuppressedRuns[ticketIdKey] = {
          fingerprint: latestTerminalFingerprint,
          reopenedUpdatedAtMs: parseIsoTimestampMs(updatedDetail.updated_at),
        };
      }

      clearBossCrewNotice(ticketIdKey);
      applyUpdatedTicketToOverview(updatedDetail);
      pruneAllStaleLaunchNotices();

      const stillSelected = String(state.selectedBossTicketId) === ticketIdKey;
      if (stillSelected) {
        const activeEl = document.activeElement;
        const focusUnclaimedOrOnReopen =
          !activeEl || activeEl === document.body || activeEl === els.bossReopenTicketBtn;
        const shouldMoveFocus =
          activeEl === els.bossReopenTicketBtn ||
          (startedWithReopenFocus && focusUnclaimedOrOnReopen);
        state.bossTicketRequestSeq += 1;
        state.selectedBossTicketDetail = updatedDetail;
        const resolvedKey = updatedDetail.ticket_key || ticketKey;
        const isResearch = isResearchProject(updatedDetail.project || detail.project);
        setBossCrewNotice(
          ticketIdKey,
          {
            message: isResearch
              ? `Reopened ${resolvedKey} to Open — ready for autopilot or Start Research.`
              : `Reopened ${resolvedKey} to Open — ready for autopilot or Start Crew.`,
            isDanger: false,
            variant: "ok",
            isLaunchNotice: false,
            isTransientReopenNotice: true,
            ticketKey: resolvedKey,
          },
          { autoDismissMs: BOSS_REOPEN_NOTICE_TTL_MS }
        );
        renderBossTicketDetail(updatedDetail);
        if (shouldMoveFocus) {
          let focusTarget = null;
          if (els.bossStartCrewBtn && !els.bossStartCrewBtn.disabled) {
            focusTarget = els.bossStartCrewBtn;
          } else if (!isResearch && els.bossCrewSkipUi) {
            focusTarget = els.bossCrewSkipUi;
          } else if (els.bossTicketTitle) {
            if (
              typeof els.bossTicketTitle.setAttribute === "function" &&
              (typeof els.bossTicketTitle.hasAttribute !== "function" ||
                !els.bossTicketTitle.hasAttribute("tabindex"))
            ) {
              els.bossTicketTitle.setAttribute("tabindex", "-1");
            }
            focusTarget = els.bossTicketTitle;
          }
          if (focusTarget && typeof focusTarget.focus === "function") {
            focusTarget.focus();
          }
        }
      }

      if (state.latestCrew) {
        renderBossActiveCrews(state.latestCrew);
      }
      void refreshTicketsOverviewOnly();
    } catch (err) {
      state.bossReopeningTicketIds.delete(ticketIdKey);
      const message = err instanceof Error ? err.message : "Failed to reopen ticket";
      setBossCrewNotice(ticketIdKey, {
        message,
        isDanger: true,
        variant: "danger",
        isLaunchNotice: false,
        isTransientReopenNotice: false,
        ticketKey,
      });
      if (
        state.selectedBossTicketDetail &&
        String(state.selectedBossTicketDetail.id) === String(state.selectedBossTicketId) &&
        String(state.selectedBossTicketDetail.id) === ticketIdKey
      ) {
        renderBossCrewControls(state.selectedBossTicketDetail);
      }
    }
  }

  async function handleStartCrewClick({ allowDone = false } = {}) {
    if (
      !state.selectedBossTicketDetail ||
      String(state.selectedBossTicketDetail.id) !== String(state.selectedBossTicketId)
    ) {
      return;
    }
    const detail = state.selectedBossTicketDetail;
    const isResearch = isResearchProject(detail.project);
    const ticketIdKey = String(detail.id);
    const ticketKey = detail.ticket_key || `#${ticketIdKey}`;
    if (
      state.bossReopeningTicketIds.has(ticketIdKey) ||
      state.bossLaunchingTicketIds.has(ticketIdKey)
    ) {
      return;
    }
    const isDone = String(detail.status || "").trim().toLowerCase() === "done";
    if (isDone && !allowDone) {
      return;
    }

    hideDarkTooltip();
    state.bossLaunchingTicketIds.add(ticketIdKey);
    state.bossCrewLaunchSeq += 1;
    if (state.bossRerunDoneConfirmTicketId === ticketIdKey) {
      state.bossRerunDoneConfirmTicketId = null;
    }
    delete state.bossReopenedSuppressedRuns[ticketIdKey];
    delete state.bossDismissedFrictionRuns[ticketIdKey];
    clearBossCrewNoticeTimer(ticketIdKey);
    delete state.bossCrewNotices[ticketIdKey];
    renderBossCrewControls(detail);

    try {
      const requestPayload = isResearch
        ? {}
        : {
            skip_ui: Boolean(els.bossCrewSkipUi && els.bossCrewSkipUi.checked),
          };
      if (allowDone) {
        requestPayload.allow_done = true;
      }
      const response = await fetch(
        `/api/tickets/${encodeURIComponent(ticketIdKey)}/start-crew`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
          },
          body: JSON.stringify(requestPayload),
        }
      );
      let body = null;
      try {
        body = await response.json();
      } catch {
        body = null;
      }
      if (!response.ok) {
        const errMsg =
          body && typeof body.detail === "string"
            ? body.detail
            : isResearch
              ? `Failed to start research (HTTP ${response.status})`
              : `Failed to start crew (HTTP ${response.status})`;
        throw new Error(errMsg);
      }

      state.bossLaunchingTicketIds.delete(ticketIdKey);
      state.bossCrewLaunchSeq += 1;
      delete state.bossDismissedFrictionRuns[ticketIdKey];

      const existingRuns =
        state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
      const filteredRuns = existingRuns.filter(
        (run) => !crewRunMatchesTicket(run, detail, (body && body.ticket_key) || ticketKey)
      );
      const nextCrew = {
        status: "ok",
        error: null,
        max_concurrent_crews: getMaxConcurrentCrews(),
        active_projects: Array.from(
          new Set([...(state.latestCrew?.active_projects || []), body.project])
        ).sort(),
        runs: [body, ...filteredRuns],
      };

      clearBossCrewNoticeTimer(ticketIdKey);
      state.bossCrewNotices[ticketIdKey] = {
        message: isResearch
          ? `Launched read-only research for ${body.ticket_key} (PID ${body.pid ?? "?"}). Output refreshes automatically.`
          : `Launched nostromo-crew for ${body.ticket_key} (PID ${body.pid ?? "?"}). Output refreshes automatically.`,
        isDanger: false,
        variant: "warn",
        isLaunchNotice: true,
        isTransientReopenNotice: false,
        ticketKey: body.ticket_key,
      };
      renderCrewRuns(nextCrew);
    } catch (err) {
      state.bossLaunchingTicketIds.delete(ticketIdKey);
      const message = err instanceof Error ? err.message : "Failed to start agent crew";
      clearBossCrewNoticeTimer(ticketIdKey);
      state.bossCrewNotices[ticketIdKey] = {
        message,
        isDanger: true,
        variant: "danger",
        isLaunchNotice: false,
        isTransientReopenNotice: false,
        ticketKey,
      };
      if (
        state.selectedBossTicketDetail &&
        String(state.selectedBossTicketDetail.id) === String(state.selectedBossTicketId) &&
        String(state.selectedBossTicketDetail.id) === ticketIdKey
      ) {
        renderBossCrewControls(state.selectedBossTicketDetail);
      }
    }
  }

  const BOSS_TRIAGE_WATCHED_STATUSES = new Set(["blocked", "done"]);
  const BOSS_TRIAGE_COPY = {
    awaiting: {
      label: "Awaiting Boss triage…",
      tooltip:
        "Latest comment is from the ticket author — Boss Comment Watcher will triage automatically on the next autopilot sweep.",
    },
    handled: {
      label: "Handled by Boss",
      tooltip: "Boss has already replied to the latest author comment on this ticket.",
    },
  };

  function deriveBossDialogueTriageState(detail) {
    if (!detail || typeof detail !== "object") {
      return "none";
    }
    const status = String(detail.status || "").trim().toLowerCase();
    if (!BOSS_TRIAGE_WATCHED_STATUSES.has(status)) {
      return "none";
    }
    const context = Array.isArray(detail.context) ? detail.context : [];
    const comments = context.filter(
      (entry) => String(entry && entry.kind ? entry.kind : "").trim().toLowerCase() === "comment"
    );
    if (comments.length === 0) {
      return "none";
    }
    let lastUserIdx = -1;
    let lastBossIdx = -1;
    for (let i = 0; i < comments.length; i += 1) {
      const role = String(comments[i] && comments[i].role ? comments[i].role : "")
        .trim()
        .toLowerCase();
      if (role === "user") {
        lastUserIdx = i;
      } else if (role === "boss") {
        lastBossIdx = i;
      }
    }
    if (lastUserIdx === -1) {
      return "none";
    }
    if (lastUserIdx === comments.length - 1) {
      return "awaiting";
    }
    if (lastBossIdx > lastUserIdx) {
      return "handled";
    }
    return "none";
  }

  function renderBossDialogueTriageStatus(detail) {
    const pill = els.bossDialogueTriageStatus;
    if (!pill) {
      return "none";
    }
    const triageState = deriveBossDialogueTriageState(detail);
    pill.setAttribute("data-triage-state", triageState);
    if (pill.dataset) {
      pill.dataset.triageState = triageState;
    }
    pill.classList.remove("is-awaiting", "is-handled");
    if (triageState === "awaiting" || triageState === "handled") {
      const meta = BOSS_TRIAGE_COPY[triageState];
      pill.textContent = meta.label;
      pill.classList.add(triageState === "awaiting" ? "is-awaiting" : "is-handled");
      pill.classList.remove("hidden");
      setCustomTooltip(pill, meta.tooltip);
    } else {
      pill.textContent = "";
      pill.classList.add("hidden");
      setCustomTooltip(pill, "");
    }
    return triageState;
  }

  function getBossDialogueScrollContainer() {
    return els.bossDialogueViewport || els.bossDialogueThread || null;
  }

  function getBossDialogueScrollMetrics(container) {
    if (!container) {
      return {
        scrollTop: 0,
        scrollLeft: 0,
        scrollHeight: 0,
        clientHeight: 0,
        maxScrollTop: 0,
        distanceFromBottom: 0,
        hasOverflow: false,
        hasLayoutMetrics: false,
      };
    }
    const scrollTop =
      typeof container.scrollTop === "number" && Number.isFinite(container.scrollTop)
        ? Math.max(0, container.scrollTop)
        : 0;
    const scrollLeft =
      typeof container.scrollLeft === "number" && Number.isFinite(container.scrollLeft)
        ? Math.max(0, container.scrollLeft)
        : 0;
    const scrollHeight =
      typeof container.scrollHeight === "number" && Number.isFinite(container.scrollHeight)
        ? Math.max(0, container.scrollHeight)
        : 0;
    const clientHeight =
      typeof container.clientHeight === "number" && Number.isFinite(container.clientHeight)
        ? Math.max(0, container.clientHeight)
        : 0;
    const hasLayoutMetrics = scrollHeight > 0 && clientHeight > 0;
    const maxScrollTop = hasLayoutMetrics ? Math.max(0, scrollHeight - clientHeight) : 0;
    const hasOverflow = hasLayoutMetrics && maxScrollTop > 1;
    const distanceFromBottom = hasLayoutMetrics ? Math.max(0, maxScrollTop - scrollTop) : 0;
    return {
      scrollTop,
      scrollLeft,
      scrollHeight,
      clientHeight,
      maxScrollTop,
      distanceFromBottom,
      hasOverflow,
      hasLayoutMetrics,
    };
  }

  function scrollBossDialogueToBottom(container, { smooth = false } = {}) {
    if (!container) {
      return;
    }
    const metrics = getBossDialogueScrollMetrics(container);
    const targetTop = metrics.maxScrollTop;
    if (smooth && typeof container.scrollTo === "function") {
      container.scrollTo({
        top: targetTop,
        behavior: getScrollBehavior(),
      });
    } else {
      container.scrollTop = targetTop;
    }
    if (container.dataset) {
      container.dataset.scrollAutoFollowed = "1";
    }
  }

  function updateBossDialogueJumpLatest() {
    const btn = els.bossDialogueJumpLatest;
    if (!btn) {
      return;
    }
    const viewport = els.bossDialogueViewport;
    if (
      !viewport ||
      !state.selectedBossTicketDetail ||
      (els.bossDialogueDetail && els.bossDialogueDetail.classList.contains("hidden"))
    ) {
      btn.classList.add("hidden");
      return;
    }
    const metrics = getBossDialogueScrollMetrics(viewport);
    const shouldShow =
      metrics.hasOverflow &&
      metrics.distanceFromBottom > BOSS_DIALOGUE_JUMP_LATEST_THRESHOLD_PX;
    btn.classList.toggle("hidden", !shouldShow);
  }

  function buildBossDialogueEntryNode(
    detail,
    entry,
    origIdx,
    { clamp = true, noteIdPrefix = "boss-msg" } = {}
  ) {
    const entryKey = `ticket-msg|${detail.id}|${entry.id ?? origIdx}|${entry.created_at || ""}`;
    const roleClass =
      entry.role === "boss" ? "is-boss" : entry.role === "user" ? "is-user" : "";
    const li = el("li", `boss-dialogue-msg ${roleClass}`.trim());
    li.setAttribute("data-context-entry-key", entryKey);

    const hdr = el("div", "boss-dialogue-msg-header");
    const leftMeta = el("div", "boss-dialogue-meta-group");
    const roleVariant =
      entry.role === "boss" ? "info" : entry.role === "user" ? "ok" : "neutral";
    const roleLabel = formatActorRoleLabel(entry.role);
    leftMeta.appendChild(el("span", `badge badge-${roleVariant}`, roleLabel));

    const kindLabel = formatTimelineKindLabel(entry.kind);
    const detailMetaParts = [kindLabel, entry.artifact_path].filter(Boolean);
    if (detailMetaParts.length > 0) {
      leftMeta.appendChild(el("span", "panel-meta mono", detailMetaParts.join(" · ")));
    }
    hdr.appendChild(leftMeta);
    hdr.appendChild(el("span", "panel-meta mono", formatTimestamp(entry.created_at)));

    const isStatusChange =
      String(entry.kind || "").trim().toLowerCase() === "status_change";
    const displayContent = isStatusChange
      ? formatStatusChangeContent(entry.content)
      : entry.content;

    li.appendChild(hdr);
    li.appendChild(
      createClampableMarkdown({
        text: displayContent,
        fallback: "—",
        clampClass: "md-clamped-msg",
        maxLines: MSG_CLAMP_4_LINES,
        maxChars: MSG_CLAMP_4_CHARS,
        key: entryKey,
        bodyClass: "boss-dialogue-msg-body",
        noteIdPrefix,
        allowClamp: clamp,
        project: detail.project || "",
      })
    );
    return li;
  }

  function renderBossDialogueModal(detail, { resetScroll = false } = {}) {
    if (!state.bossDialogueModalOpen || !els.bossDialogueModalThread) {
      return;
    }
    if (!detail) {
      closeBossDialogueModal({ restoreFocus: false, preserveNavigation: true });
      return;
    }

    state.bossDialogueModalTicketId = String(detail.id);
    const allEntries = Array.isArray(detail.context) ? detail.context : [];
    const dialogueEntries = allEntries.filter(
      (entry) => entry.kind === "comment" && (entry.role === "boss" || entry.role === "user")
    );
    const visibleEntries =
      state.bossDialogueMode === "chat" ? dialogueEntries : allEntries;

    if (els.bossDialogueModalKey) {
      els.bossDialogueModalKey.textContent = detail.ticket_key || "—";
    }
    if (els.bossDialogueModalTitle) {
      els.bossDialogueModalTitle.textContent = detail.title || "—";
    }
    if (els.bossDialogueModalModeChat) {
      const isChat = state.bossDialogueMode === "chat";
      els.bossDialogueModalModeChat.classList.toggle("is-active", isChat);
      els.bossDialogueModalModeChat.setAttribute("aria-pressed", String(isChat));
    }
    if (els.bossDialogueModalModeAll) {
      const isAll = state.bossDialogueMode === "all";
      els.bossDialogueModalModeAll.classList.toggle("is-active", isAll);
      els.bossDialogueModalModeAll.setAttribute("aria-pressed", String(isAll));
    }
    if (els.bossDialogueModalCount) {
      els.bossDialogueModalCount.textContent =
        state.bossDialogueMode === "chat"
          ? `${dialogueEntries.length} dialogue (${allEntries.length} total)`
          : `${allEntries.length} timeline entries`;
    }

    const modalThreadEl = els.bossDialogueModalThread;
    const modalBodyEl = els.bossDialogueModalBody;
    const nextFingerprint = buildBossDialogueThreadFingerprint(
      detail,
      state.bossDialogueMode,
      true,
      visibleEntries.length,
      visibleEntries,
      0
    );
    const prevFingerprint =
      typeof modalThreadEl.getAttribute === "function"
        ? modalThreadEl.getAttribute("data-render-fingerprint")
        : null;
    const hasModalChildren = Boolean(
      (modalThreadEl.children && modalThreadEl.children.length > 0) ||
        (modalThreadEl.childNodes && modalThreadEl.childNodes.length > 0)
    );
    if (prevFingerprint === nextFingerprint && hasModalChildren) {
      if (resetScroll && modalBodyEl) {
        modalBodyEl.scrollTop = 0;
        modalBodyEl.scrollLeft = 0;
      }
      return;
    }

    const prevModalTicketId =
      typeof modalThreadEl.getAttribute === "function"
        ? modalThreadEl.getAttribute("data-rendered-ticket-id") || ""
        : "";
    const sameModalTicket = prevModalTicketId === String(detail.id);
    const prevMetrics = getBossDialogueScrollMetrics(modalBodyEl);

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

    if (visibleEntries.length === 0) {
      const emptyLi = el("li", "workload-idle-strip");
      emptyLi.textContent =
        state.bossDialogueMode === "chat"
          ? "No Boss ↔ Author dialogue yet — ask the author about the reasoning below."
          : "No timeline entries recorded yet.";
      swapChildren(modalThreadEl, emptyLi);
    } else {
      const frag =
        typeof document.createDocumentFragment === "function"
          ? document.createDocumentFragment()
          : null;
      const nodes = [];
      for (let i = 0; i < visibleEntries.length; i += 1) {
        const li = buildBossDialogueEntryNode(detail, visibleEntries[i], i, {
          clamp: false,
          noteIdPrefix: "boss-modal-msg",
        });
        if (frag) {
          frag.appendChild(li);
        } else {
          nodes.push(li);
        }
      }
      if (frag) {
        swapChildren(modalThreadEl, frag);
      } else {
        swapChildren(modalThreadEl, ...nodes);
      }
    }

    if (typeof modalThreadEl.setAttribute === "function") {
      modalThreadEl.setAttribute("data-render-fingerprint", nextFingerprint);
      modalThreadEl.setAttribute("data-rendered-ticket-id", String(detail.id));
    }
    if (modalBodyEl && typeof modalBodyEl.setAttribute === "function") {
      modalBodyEl.setAttribute("data-rendered-ticket-id", String(detail.id));
    }

    if (modalBodyEl) {
      if (resetScroll || !sameModalTicket) {
        modalBodyEl.scrollTop = 0;
        modalBodyEl.scrollLeft = 0;
      } else if (
        prevMetrics.hasLayoutMetrics &&
        prevMetrics.hasOverflow &&
        prevMetrics.distanceFromBottom <= BOSS_DIALOGUE_AUTO_FOLLOW_THRESHOLD_PX
      ) {
        scrollBossDialogueToBottom(modalBodyEl, { smooth: false });
      } else {
        modalBodyEl.scrollTop = prevMetrics.scrollTop;
        modalBodyEl.scrollLeft = prevMetrics.scrollLeft;
      }
    }
  }

  function openBossDialogueModal(triggerEl = null) {
    if (
      !state.selectedBossTicketDetail ||
      !els.bossDialogueModalBackdrop ||
      !els.bossDialogueModal
    ) {
      return;
    }
    hideDarkTooltip();
    state.bossDialogueModalOpen = true;
    state.bossDialogueModalTicketId = String(state.selectedBossTicketDetail.id);
    state.bossDialogueModalTriggerEl =
      triggerEl || els.bossDialogueExpandBtn || document.activeElement || null;

    if (
      !state.bossDialogueModalHistoryPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.pushState === "function"
    ) {
      try {
        const prevState =
          window.history.state && typeof window.history.state === "object"
            ? window.history.state
            : {};
        window.history.pushState({ ...prevState, __bossDialogueModal: true }, "");
        state.bossDialogueModalHistoryPushed = true;
      } catch (_histErr) {
        state.bossDialogueModalHistoryPushed = false;
      }
    }

    els.bossDialogueModalBackdrop.classList.remove("hidden");
    els.bossDialogueModalBackdrop.setAttribute("aria-hidden", "false");
    syncModalBodyLock();

    renderBossDialogueModal(state.selectedBossTicketDetail, { resetScroll: true });

    if (els.bossDialogueModalClose && typeof els.bossDialogueModalClose.focus === "function") {
      els.bossDialogueModalClose.focus();
    } else if (typeof els.bossDialogueModal.focus === "function") {
      els.bossDialogueModal.focus();
    }
  }

  function closeBossDialogueModal({
    restoreFocus = true,
    fromPopstate = false,
    preserveNavigation = false,
  } = {}) {
    if (!state.bossDialogueModalOpen) {
      return;
    }
    const prevTrigger = state.bossDialogueModalTriggerEl || els.bossDialogueExpandBtn;

    state.bossDialogueModalOpen = false;
    state.bossDialogueModalTicketId = null;
    state.bossDialogueModalTriggerEl = null;

    hideDarkTooltip();
    if (els.bossDialogueModalBackdrop) {
      els.bossDialogueModalBackdrop.classList.add("hidden");
      els.bossDialogueModalBackdrop.setAttribute("aria-hidden", "true");
    }
    if (
      els.bossDialogueModalThread &&
      typeof els.bossDialogueModalThread.removeAttribute === "function"
    ) {
      els.bossDialogueModalThread.removeAttribute("data-render-fingerprint");
      els.bossDialogueModalThread.removeAttribute("data-rendered-ticket-id");
    }
    if (
      els.bossDialogueModalBody &&
      typeof els.bossDialogueModalBody.removeAttribute === "function"
    ) {
      els.bossDialogueModalBody.removeAttribute("data-rendered-ticket-id");
    }
    syncModalBodyLock();

    if (state.bossDialogueModalHistoryPushed) {
      state.bossDialogueModalHistoryPushed = false;
      if (!fromPopstate && typeof window !== "undefined" && window.history) {
        if (!preserveNavigation && typeof window.history.back === "function") {
          state.bossDialogueModalIgnoringPopstate = true;
          state.ignoringOverlayPopstate = true;
          try {
            window.history.back();
          } catch (_backErr) {
            state.bossDialogueModalIgnoringPopstate = false;
            state.ignoringOverlayPopstate = false;
          }
        } else if (
          typeof window.history.replaceState === "function" &&
          window.history.state &&
          typeof window.history.state === "object" &&
          window.history.state.__bossDialogueModal
        ) {
          const cleaned = { ...window.history.state };
          delete cleaned.__bossDialogueModal;
          try {
            window.history.replaceState(
              Object.keys(cleaned).length > 0 ? cleaned : null,
              ""
            );
          } catch (_replaceErr) {
            // ignore history replace errors
          }
        }
      }
    }

    if (restoreFocus) {
      const targetFocus =
        (prevTrigger &&
          prevTrigger.isConnected !== false &&
          typeof prevTrigger.focus === "function" &&
          prevTrigger) ||
        (els.bossDialogueExpandBtn &&
          els.bossDialogueExpandBtn.isConnected !== false &&
          typeof els.bossDialogueExpandBtn.focus === "function" &&
          els.bossDialogueExpandBtn) ||
        null;
      if (targetFocus) {
        targetFocus.focus();
      }
    }
  }

  function setBossDialogueMode(nextMode, { fromModal = false } = {}) {
    const resolvedMode = nextMode === "all" ? "all" : "chat";
    const changed = state.bossDialogueMode !== resolvedMode;
    state.bossDialogueMode = resolvedMode;
    if (changed) {
      state.bossDialoguePendingScrollBehavior = { type: "anchor-bottom" };
    }
    if (state.selectedBossTicketDetail) {
      renderBossTicketDetail(state.selectedBossTicketDetail);
      if (fromModal && state.bossDialogueModalOpen) {
        renderBossDialogueModal(state.selectedBossTicketDetail, { resetScroll: changed });
      }
    }
  }

  function renderBossTicketDetail(detail) {
    if (!els.bossDialogueDetail || !els.bossDialogueEmpty) {
      return;
    }
    if (!detail) {
      state.bossDialoguePendingScrollBehavior = null;
      state.bossDialogueNeedsAnchorOnTabShow = false;
      clearBossSpotlightHighlight();
      if (state.bossDialogueModalOpen) {
        closeBossDialogueModal({ restoreFocus: false, preserveNavigation: true });
      }
      els.bossDialogueDetail.classList.add("hidden");
      els.bossDialogueEmpty.classList.remove("hidden");
      if (els.bossDialogueJumpLatest) {
        els.bossDialogueJumpLatest.classList.add("hidden");
      }
      if (els.bossTicketDescription && typeof els.bossTicketDescription.removeAttribute === "function") {
        els.bossTicketDescription.removeAttribute("data-render-fingerprint");
      }
      if (els.bossDialogueViewport && typeof els.bossDialogueViewport.removeAttribute === "function") {
        els.bossDialogueViewport.removeAttribute("data-rendered-ticket-id");
      }
      if (els.bossDialogueThread && typeof els.bossDialogueThread.removeAttribute === "function") {
        els.bossDialogueThread.removeAttribute("data-render-fingerprint");
        els.bossDialogueThread.removeAttribute("data-rendered-ticket-id");
      }
      if (els.bossWorkflowGraph && typeof els.bossWorkflowGraph.removeAttribute === "function") {
        els.bossWorkflowGraph.removeAttribute("data-render-fingerprint");
        els.bossWorkflowGraph.removeAttribute("data-rendered-ticket-id");
        els.bossWorkflowGraph.removeAttribute("data-bounce-aligned");
      }
      syncBossMobileDetailTicketKey("—");
      renderBossCrewControls(null);
      renderBossDialogueTriageStatus(null);
      if (typeof updateUberContextPill === "function") {
        updateUberContextPill();
      }
      return;
    }

    els.bossDialogueEmpty.classList.add("hidden");
    els.bossDialogueDetail.classList.remove("hidden");
    setNotice(els.bossDialogueError, null);
    syncBossMobileDetailTicketKey(detail.ticket_key);
    renderBossCrewControls(detail);
    if (typeof updateUberContextPill === "function") {
      updateUberContextPill();
    }

    els.bossTicketKey.textContent = detail.ticket_key;
    if (els.bossOpenTicketsBtn) {
      if (detail.ticket_key) {
        if (els.bossOpenTicketsBtn.dataset) {
          els.bossOpenTicketsBtn.dataset.ticketKey = detail.ticket_key;
        }
        els.bossOpenTicketsBtn.classList.remove("hidden");
      } else {
        els.bossOpenTicketsBtn.classList.add("hidden");
      }
    }
    els.bossTicketProject.textContent = detail.project;
    els.bossTicketType.textContent = formatTicketTypeLabel(detail.type);
    setBadge(
      els.bossTicketStatus,
      formatTicketStatusLabel(detail.status),
      ticketStatusVariant(detail.status)
    );
    if (els.bossTicketDuration) {
      const durRun = getEffectiveTicketRun(detail);
      const isRunLive = Boolean(durRun && durRun.status === "running");
      let durationLabel = "";
      if (isRunLive && durRun.started_at) {
        const liveSecs = computeElapsedSeconds(durRun.started_at);
        if (liveSecs !== null) {
          durationLabel = `Running · ${formatCompactElapsed(liveSecs)}`;
          els.bossTicketDuration.setAttribute("data-crew-elapsed-run", durRun.started_at);
          els.bossTicketDuration.setAttribute("data-crew-elapsed-prefix", "Running · ");
        }
      } else {
        els.bossTicketDuration.removeAttribute("data-crew-elapsed-run");
        els.bossTicketDuration.removeAttribute("data-crew-elapsed-prefix");
        if (durRun && typeof durRun.total_duration_sec === "number" && durRun.total_duration_sec > 0) {
          durationLabel = `Duration: ${formatCompactElapsed(durRun.total_duration_sec)}`;
        } else if (durRun && durRun.started_at && durRun.finished_at) {
          const secs = computeElapsedSeconds(durRun.started_at, durRun.finished_at);
          if (secs !== null && secs > 0) {
            durationLabel = `Duration: ${formatCompactElapsed(secs)}`;
          }
        } else if (
          String(detail.status || "").trim().toLowerCase() === "done" &&
          detail.created_at &&
          detail.updated_at
        ) {
          const fallbackSecs = computeElapsedSeconds(detail.created_at, detail.updated_at);
          if (fallbackSecs !== null && fallbackSecs > 0) {
            durationLabel = `Duration: ${formatCompactElapsed(fallbackSecs)}`;
          }
        }
      }
      if (durationLabel) {
        els.bossTicketDuration.textContent = durationLabel;
        els.bossTicketDuration.classList.remove("hidden");
        els.bossTicketDuration.classList.toggle("is-live", isRunLive);
      } else {
        els.bossTicketDuration.textContent = "";
        els.bossTicketDuration.classList.add("hidden");
        els.bossTicketDuration.classList.remove("is-live");
      }
      syncCrewElapsedTicker();
    }
    els.bossTicketTitle.textContent = detail.title;

    const branchParts = [];
    if (detail.branch) {
      branchParts.push(`branch: ${detail.branch}`);
    }
    if (detail.commit_hash) {
      branchParts.push(`commit: ${detail.commit_hash}`);
    }
    if (branchParts.length > 0) {
      const nextBranchText = branchParts.join(" · ");
      els.bossTicketBranchRow.classList.remove("hidden");
      if (els.bossTicketBranchRow.textContent !== nextBranchText) {
        els.bossTicketBranchRow.textContent = nextBranchText;
      }
    } else {
      if (els.bossTicketBranchRow.textContent) {
        els.bossTicketBranchRow.textContent = "";
      }
      els.bossTicketBranchRow.classList.add("hidden");
    }

    applyClampToMarkdownElement(els.bossTicketDescription, els.bossTicketDescriptionActions, {
      text: detail.description,
      fallback: "No initial description provided by the ticket author.",
      clampClass: "md-clamped-desc",
      maxLines: DESC_CLAMP_3_LINES,
      maxChars: DESC_CLAMP_3_CHARS,
      key: `ticket-desc|${detail.id}`,
    });

    const allEntries = Array.isArray(detail.context) ? detail.context : [];
    const dialogueEntries = allEntries.filter(
      (entry) => entry.kind === "comment" && (entry.role === "boss" || entry.role === "user")
    );
    const visibleEntries =
      state.bossDialogueMode === "chat" ? dialogueEntries : allEntries;

    if (els.bossDialogueModeChat) {
      const isChat = state.bossDialogueMode === "chat";
      els.bossDialogueModeChat.classList.toggle("is-active", isChat);
      els.bossDialogueModeChat.setAttribute("aria-pressed", String(isChat));
    }
    if (els.bossDialogueModeAll) {
      const isAll = state.bossDialogueMode === "all";
      els.bossDialogueModeAll.classList.toggle("is-active", isAll);
      els.bossDialogueModeAll.setAttribute("aria-pressed", String(isAll));
    }
    if (els.bossDialogueHeading) {
      els.bossDialogueHeading.textContent =
        state.bossDialogueMode === "all"
          ? "Full Ticket Timeline"
          : "Boss ↔ Ticket Author Dialogue";
    }

    els.bossDialogueCount.textContent =
      state.bossDialogueMode === "chat"
        ? `${dialogueEntries.length} dialogue (${allEntries.length} total)`
        : `${allEntries.length} timeline entries`;

    renderBossDialogueTriageStatus(detail);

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

    const threadEl = els.bossDialogueThread;
    const scrollContainer = getBossDialogueScrollContainer();
    const pendingScroll = state.bossDialoguePendingScrollBehavior;
    state.bossDialoguePendingScrollBehavior = null;
    const threadExpanded = Boolean(state.bossThreadExpanded[detail.id]);
    const startIdx =
      !threadExpanded && visibleEntries.length > DEFAULT_BOSS_DIALOGUE_LIMIT
        ? visibleEntries.length - DEFAULT_BOSS_DIALOGUE_LIMIT
        : 0;
    const shownEntries = visibleEntries.length > 0 ? visibleEntries.slice(startIdx) : [];

    const nextThreadFingerprint =
      typeof buildBossDialogueThreadFingerprint === "function"
        ? buildBossDialogueThreadFingerprint(
            detail,
            state.bossDialogueMode,
            threadExpanded,
            visibleEntries.length,
            shownEntries,
            startIdx
          )
        : [
            String(detail.id),
            detail.project || "",
            state.bossDialogueMode || "chat",
            threadExpanded ? "1" : "0",
            String(visibleEntries.length),
            ...shownEntries.map(
              (entry, i) =>
                `${entry.id ?? startIdx + i}|${entry.role || ""}|${entry.kind || ""}|${entry.artifact_path || ""}|${entry.created_at || ""}|${entry.content ?? ""}`
            ),
          ].join("\u0000");

    const prevThreadFingerprint =
      threadEl && typeof threadEl.getAttribute === "function"
        ? threadEl.getAttribute("data-render-fingerprint")
        : null;
    const hasThreadChildren = Boolean(
      threadEl &&
        ((threadEl.children && threadEl.children.length > 0) ||
          (threadEl.childNodes && threadEl.childNodes.length > 0))
    );
    if (prevThreadFingerprint === nextThreadFingerprint && hasThreadChildren) {
      if (typeof clearBossSpotlightHighlight === "function") {
        clearBossSpotlightHighlight();
      }
      if (pendingScroll && pendingScroll.type === "anchor-bottom" && scrollContainer) {
        scrollBossDialogueToBottom(scrollContainer, { smooth: false });
      }
      updateBossDialogueJumpLatest();
      if (state.bossDialogueModalOpen) {
        renderBossDialogueModal(detail);
      }
      return;
    }

    const prevThreadTicketId =
      threadEl && typeof threadEl.getAttribute === "function"
        ? threadEl.getAttribute("data-rendered-ticket-id") || ""
        : "";
    const sameRenderedTicket = prevThreadTicketId === String(detail.id);
    const prevMetrics = getBossDialogueScrollMetrics(scrollContainer);

    if (visibleEntries.length === 0) {
      if (els.bossDialogueDisclosureBar) {
        swapChildren(els.bossDialogueDisclosureBar);
        els.bossDialogueDisclosureBar.classList.add("hidden");
      }
      const emptyLi = el("li", "workload-idle-strip");
      emptyLi.textContent =
        state.bossDialogueMode === "chat"
          ? "No Boss ↔ Author dialogue yet — ask the author about the reasoning below."
          : "No timeline entries recorded yet.";
      swapChildren(threadEl, emptyLi);
      if (threadEl && typeof threadEl.setAttribute === "function") {
        threadEl.setAttribute("data-render-fingerprint", nextThreadFingerprint);
        threadEl.setAttribute("data-rendered-ticket-id", String(detail.id));
      }
      if (els.bossDialogueViewport && typeof els.bossDialogueViewport.setAttribute === "function") {
        els.bossDialogueViewport.setAttribute("data-rendered-ticket-id", String(detail.id));
      }
      if (!sameRenderedTicket && scrollContainer) {
        scrollContainer.scrollTop = 0;
        scrollContainer.scrollLeft = 0;
      }
      if (els.bossDialogueJumpLatest) {
        els.bossDialogueJumpLatest.classList.add("hidden");
      }
      if (state.bossDialogueModalOpen) {
        renderBossDialogueModal(detail);
      }
      return;
    }

    if (els.bossDialogueDisclosureBar) {
      if (visibleEntries.length > DEFAULT_BOSS_DIALOGUE_LIMIT) {
        const hiddenCount = visibleEntries.length - DEFAULT_BOSS_DIALOGUE_LIMIT;
        const threadToggleBtn = el(
          "button",
          "btn-secondary btn-disclosure boss-dialogue-disclosure-btn",
          threadExpanded
            ? `Show latest ${DEFAULT_BOSS_DIALOGUE_LIMIT}`
            : `Earlier messages (${hiddenCount})`
        );
        threadToggleBtn.type = "button";
        threadToggleBtn.setAttribute("aria-expanded", String(threadExpanded));
        threadToggleBtn.addEventListener("click", () => {
          const expanding = !state.bossThreadExpanded[detail.id];
          const activeContainer = getBossDialogueScrollContainer();
          if (expanding && activeContainer) {
            const beforeMetrics = getBossDialogueScrollMetrics(activeContainer);
            state.bossDialoguePendingScrollBehavior = {
              type: "preserve-prepend-anchor",
              prevScrollHeight: beforeMetrics.scrollHeight,
              prevScrollTop: beforeMetrics.scrollTop,
            };
          } else {
            state.bossDialoguePendingScrollBehavior = { type: "anchor-bottom" };
          }
          state.bossThreadExpanded[detail.id] = expanding;
          if (state.selectedBossTicketDetail) {
            renderBossTicketDetail(state.selectedBossTicketDetail);
          }
        });
        if (typeof document.createDocumentFragment === "function") {
          const discFrag = document.createDocumentFragment();
          discFrag.appendChild(threadToggleBtn);
          swapChildren(els.bossDialogueDisclosureBar, discFrag);
        } else {
          swapChildren(els.bossDialogueDisclosureBar, threadToggleBtn);
        }
        els.bossDialogueDisclosureBar.classList.remove("hidden");
      } else {
        swapChildren(els.bossDialogueDisclosureBar);
        els.bossDialogueDisclosureBar.classList.add("hidden");
      }
    }

    const threadFrag =
      typeof document.createDocumentFragment === "function"
        ? document.createDocumentFragment()
        : null;
    const threadNodes = [];
    for (let i = 0; i < shownEntries.length; i += 1) {
      const entry = shownEntries[i];
      const origIdx = startIdx + i;
      const entryKey = `ticket-msg|${detail.id}|${entry.id ?? origIdx}|${entry.created_at || ""}`;
      const roleClass =
        entry.role === "boss" ? "is-boss" : entry.role === "user" ? "is-user" : "";
      const li = el("li", `boss-dialogue-msg ${roleClass}`.trim());
      li.setAttribute("data-context-entry-key", entryKey);

      const hdr = el("div", "boss-dialogue-msg-header");
      const leftMeta = el("div", "boss-dialogue-meta-group");
      const roleVariant =
        entry.role === "boss" ? "info" : entry.role === "user" ? "ok" : "neutral";
      const roleLabel = formatActorRoleLabel(entry.role);
      leftMeta.appendChild(el("span", `badge badge-${roleVariant}`, roleLabel));

      const kindLabel = formatTimelineKindLabel(entry.kind);
      const detailMetaParts = [kindLabel, entry.artifact_path].filter(Boolean);
      if (detailMetaParts.length > 0) {
        leftMeta.appendChild(el("span", "panel-meta mono", detailMetaParts.join(" · ")));
      }
      hdr.appendChild(leftMeta);
      hdr.appendChild(el("span", "panel-meta mono", formatTimestamp(entry.created_at)));

      const isStatusChange =
        String(entry.kind || "").trim().toLowerCase() === "status_change";
      const displayContent = isStatusChange
        ? formatStatusChangeContent(entry.content)
        : entry.content;

      li.appendChild(hdr);
      li.appendChild(
        createClampableMarkdown({
          text: displayContent,
          fallback: "—",
          clampClass: "md-clamped-msg",
          maxLines: MSG_CLAMP_4_LINES,
          maxChars: MSG_CLAMP_4_CHARS,
          key: entryKey,
          bodyClass: "boss-dialogue-msg-body",
          noteIdPrefix: "boss-msg",
          project: detail.project || "",
        })
      );
      if (threadFrag) {
        threadFrag.appendChild(li);
      } else {
        threadNodes.push(li);
      }
    }

    if (threadFrag) {
      swapChildren(threadEl, threadFrag);
    } else {
      swapChildren(threadEl, ...threadNodes);
    }
    if (threadEl && typeof threadEl.setAttribute === "function") {
      threadEl.setAttribute("data-render-fingerprint", nextThreadFingerprint);
      threadEl.setAttribute("data-rendered-ticket-id", String(detail.id));
    }
    if (els.bossDialogueViewport && typeof els.bossDialogueViewport.setAttribute === "function") {
      els.bossDialogueViewport.setAttribute("data-rendered-ticket-id", String(detail.id));
    }

    if (scrollContainer) {
      if (pendingScroll && pendingScroll.type === "spotlight") {
        // Spotlight jump will scroll the target entry into view without bottom override.
      } else if (pendingScroll && pendingScroll.type === "preserve-prepend-anchor") {
        const nextMetrics = getBossDialogueScrollMetrics(scrollContainer);
        const heightDelta = Math.max(0, nextMetrics.scrollHeight - pendingScroll.prevScrollHeight);
        scrollContainer.scrollTop = Math.max(0, pendingScroll.prevScrollTop + heightDelta);
        scrollContainer.scrollLeft = prevMetrics.scrollLeft;
        if (scrollContainer.dataset) {
          scrollContainer.dataset.scrollAutoFollowed = "1";
        }
      } else if ((pendingScroll && pendingScroll.type === "anchor-bottom") || !sameRenderedTicket) {
        const nextMetrics = getBossDialogueScrollMetrics(scrollContainer);
        scrollBossDialogueToBottom(scrollContainer, { smooth: false });
        scrollContainer.scrollLeft = 0;
        if (
          scrollContainer === els.bossDialogueViewport &&
          (state.activeTab !== "boss" || !nextMetrics.hasLayoutMetrics)
        ) {
          state.bossDialogueNeedsAnchorOnTabShow = true;
        } else {
          state.bossDialogueNeedsAnchorOnTabShow = false;
        }
      } else {
        const wasPinnedToBottom =
          prevMetrics.hasLayoutMetrics &&
          prevMetrics.distanceFromBottom <= BOSS_DIALOGUE_AUTO_FOLLOW_THRESHOLD_PX;
        if (wasPinnedToBottom) {
          scrollBossDialogueToBottom(scrollContainer, { smooth: false });
        } else {
          scrollContainer.scrollTop = prevMetrics.scrollTop;
          scrollContainer.scrollLeft = prevMetrics.scrollLeft;
        }
      }
    }
    updateBossDialogueJumpLatest();
    if (state.bossDialogueModalOpen) {
      renderBossDialogueModal(detail);
    }
  }

  function scrollBossDesktopDetailIntoView() {
    if (isMobileBossViewport() || state.activeTab !== "boss") {
      return;
    }
    const detailVisible = Boolean(
      els.bossDialogueDetail && !els.bossDialogueDetail.classList.contains("hidden")
    );
    const headerEl =
      detailVisible && typeof els.bossDialogueDetail.querySelector === "function"
        ? els.bossDialogueDetail.querySelector(".boss-dialogue-header")
        : null;
    const scrollTarget =
      (detailVisible ? els.bossDialogueDetail : null) || headerEl || els.bossTicketsPanel;
    if (scrollTarget && typeof scrollTarget.scrollIntoView === "function") {
      scrollTarget.scrollIntoView({
        behavior: getScrollBehavior(),
        block: "start",
      });
    }
  }

  function findTicketByKeyInList(ticketKey) {
    const normalized = normalizeTicketKey(ticketKey);
    if (!normalized) {
      return null;
    }
    const allTickets =
      state.latestTickets && Array.isArray(state.latestTickets.tickets)
        ? state.latestTickets.tickets
        : [];
    return allTickets.find((t) => normalizeTicketKey(t.ticket_key) === normalized) || null;
  }

  async function selectBossTicket(
    ticketId,
    {
      openMobileDetail = false,
      scrollToDetail = false,
      scrollDesktopDetail = false,
      ticketKey = "",
    } = {}
  ) {
    const isTicketSwitch =
      state.selectedBossTicketId === null ||
      String(state.selectedBossTicketId) !== String(ticketId);
    state.bossTicketRequestSeq += 1;
    const requestSeq = state.bossTicketRequestSeq;
    state.selectedBossTicketId = ticketId;

    const resolvedKey = resolveBossTicketKey(ticketId, ticketKey);

    if (isTicketSwitch) {
      state.bossRerunDoneConfirmTicketId = null;
      state.bossDialoguePendingScrollBehavior = { type: "anchor-bottom" };
      clearBossSpotlightHighlight();
      if (state.bossDialogueModalOpen) {
        closeBossDialogueModal({ restoreFocus: false, preserveNavigation: true });
      }
      clearTransientReopenNotices(ticketId);
      state.selectedBossTicketDetail = null;
      if (els.bossDialogueDetail) {
        els.bossDialogueDetail.classList.add("hidden");
      }
      if (els.bossDialogueEmpty) {
        els.bossDialogueEmpty.classList.remove("hidden");
      }
      if (els.bossDialogueJumpLatest) {
        els.bossDialogueJumpLatest.classList.add("hidden");
      }
      if (els.bossTicketDescription) {
        els.bossTicketDescription.scrollTop = 0;
        els.bossTicketDescription.scrollLeft = 0;
        if (typeof els.bossTicketDescription.removeAttribute === "function") {
          els.bossTicketDescription.removeAttribute("data-render-fingerprint");
        }
      }
      if (els.bossDialogueViewport) {
        els.bossDialogueViewport.scrollTop = 0;
        els.bossDialogueViewport.scrollLeft = 0;
        if (typeof els.bossDialogueViewport.removeAttribute === "function") {
          els.bossDialogueViewport.removeAttribute("data-rendered-ticket-id");
        }
      }
      if (els.bossDialogueThread) {
        els.bossDialogueThread.scrollTop = 0;
        els.bossDialogueThread.scrollLeft = 0;
        if (typeof els.bossDialogueThread.removeAttribute === "function") {
          els.bossDialogueThread.removeAttribute("data-render-fingerprint");
          els.bossDialogueThread.removeAttribute("data-rendered-ticket-id");
        }
      }
      if (els.bossWorkflowGraph) {
        const prevRail =
          typeof els.bossWorkflowGraph.querySelector === "function"
            ? els.bossWorkflowGraph.querySelector(".workflow-graph-rail")
            : null;
        if (prevRail) {
          prevRail.scrollLeft = 0;
        }
        if (typeof els.bossWorkflowGraph.removeAttribute === "function") {
          els.bossWorkflowGraph.removeAttribute("data-render-fingerprint");
          els.bossWorkflowGraph.removeAttribute("data-rendered-ticket-id");
          els.bossWorkflowGraph.removeAttribute("data-bounce-aligned");
        }
      }
      renderBossCrewControls(null);
      renderBossDialogueTriageStatus(null);
      if (els.bossDialogueRole) {
        els.bossDialogueRole.value = "user";
      }
      setBossComposerMode("write");
      syncBossCrewNotice({ id: ticketId });
    }
    const detailHiddenBeforeFetch = Boolean(
      els.bossDialogueDetail && els.bossDialogueDetail.classList.contains("hidden")
    );
    clearBossDetailFetchErrorNotice();
    if (openMobileDetail && isMobileBossViewport()) {
      setBossMobileView("detail", {
        scroll: scrollToDetail,
        ticketKey: resolvedKey,
      });
    } else {
      syncBossMobileDetailTicketKey(resolvedKey);
    }
    if (state.latestTickets) {
      renderBossTicketList(state.latestTickets);
    }
    if (state.latestCrew) {
      renderBossActiveCrews(state.latestCrew);
    }
    if (scrollDesktopDetail && !isMobileBossViewport() && !detailHiddenBeforeFetch) {
      scrollBossDesktopDetailIntoView();
    }
    setNotice(els.bossDialogueError, null);
    try {
      const response = await fetch(`/api/tickets/${encodeURIComponent(String(ticketId))}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error(`Failed to load ticket ${ticketId} (HTTP ${response.status})`);
      }
      const detail = await response.json();
      if (
        requestSeq !== state.bossTicketRequestSeq ||
        String(state.selectedBossTicketId) !== String(ticketId)
      ) {
        return;
      }
      clearBossDetailFetchErrorNotice();
      const scrollSnap =
        !isTicketSwitch && typeof snapshotScrollPositions === "function"
          ? snapshotScrollPositions()
          : null;
      state.selectedBossTicketDetail = detail;
      renderBossTicketDetail(detail);
      if (state.latestCrew) {
        renderBossActiveCrews(state.latestCrew);
      }
      if (scrollSnap && typeof restoreScrollPositions === "function") {
        restoreScrollPositions(scrollSnap);
      }
      if (
        (isTicketSwitch || detailHiddenBeforeFetch) &&
        openMobileDetail &&
        scrollToDetail &&
        isMobileBossViewport() &&
        state.bossMobileView === "detail"
      ) {
        scrollBossMobileDetailIntoView();
      } else if (
        (isTicketSwitch || detailHiddenBeforeFetch) &&
        scrollDesktopDetail &&
        !isMobileBossViewport()
      ) {
        scrollBossDesktopDetailIntoView();
      }
    } catch (err) {
      if (
        requestSeq !== state.bossTicketRequestSeq ||
        String(state.selectedBossTicketId) !== String(ticketId)
      ) {
        return;
      }
      const message = err instanceof Error ? err.message : "Failed to load ticket details";
      setNotice(els.bossDialogueError, message, true);
      const detailHidden = Boolean(
        els.bossDialogueDetail && els.bossDialogueDetail.classList.contains("hidden")
      );
      const inMobileDetail = isMobileBossViewport() && state.bossMobileView === "detail";
      if (detailHidden && (inMobileDetail || !isMobileBossViewport())) {
        state.bossDetailFetchError = message;
        setNotice(els.bossTicketsNotice, message, true);
      }
    }
  }

  async function navigateToTicketKey(
    rawTicketKey,
    { updateHash = true, scrollToDetail = true, pushHistory = true } = {}
  ) {
    const ticketKey = normalizeTicketKey(rawTicketKey);
    if (!RUN_NOTE_TICKET_RE.test(ticketKey)) {
      return;
    }
    hideDarkTooltip();
    if (state.bossDialogueModalOpen) {
      closeBossDialogueModal({ restoreFocus: false, preserveNavigation: true });
    }
    const uberWasOpen = Boolean(state.uberAgent && state.uberAgent.open);
    if (uberWasOpen) {
      if (
        typeof isMobileUberViewport === "function" &&
        isMobileUberViewport() &&
        typeof closeUberAgentDrawer === "function"
      ) {
        closeUberAgentDrawer({ restoreFocus: false, preserveNavigation: true });
      } else {
        state.uberAgent.navigatedWhileOpen = true;
      }
    }
    setActiveTab("boss", { updateHash: false });
    if (updateHash) {
      syncUrlHash(`#boss/${ticketKey}`, { push: Boolean(pushHistory && !uberWasOpen) });
    }

    if (!state.latestTickets) {
      state.pendingDeepLinkTicketKey = ticketKey;
      return;
    }

    state.pendingDeepLinkTicketKey = null;
    const matched = findTicketByKeyInList(ticketKey);
    if (matched) {
      if (state.bossTicketProjectFilter && matched.project !== state.bossTicketProjectFilter) {
        state.bossTicketProjectFilter = "";
      }
      if (state.bossTicketStatusFilter && matched.status !== state.bossTicketStatusFilter) {
        state.bossTicketStatusFilter = "";
      }
      const allTickets = Array.isArray(state.latestTickets.tickets)
        ? state.latestTickets.tickets
        : [];
      const idx = allTickets.findIndex((t) => String(t.id) === String(matched.id));
      if (idx >= DEFAULT_BOSS_TICKETS_LIMIT) {
        state.bossTicketsExpanded = true;
      }
      await selectBossTicket(matched.id, {
        openMobileDetail: true,
        scrollToDetail,
        scrollDesktopDetail: scrollToDetail,
        ticketKey: matched.ticket_key || ticketKey,
      });
      return;
    }

    state.bossTicketRequestSeq += 1;
    const requestSeq = state.bossTicketRequestSeq;
    clearBossDetailFetchErrorNotice();
    try {
      const response = await fetch(`/api/tickets/${encodeURIComponent(ticketKey)}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      const detail = await response.json();
      if (requestSeq !== state.bossTicketRequestSeq) {
        return;
      }
      if (!detail || detail.id === undefined || detail.id === null) {
        throw new Error("Invalid ticket detail payload");
      }
      clearBossDetailFetchErrorNotice();
      state.selectedBossTicketId = detail.id;
      state.selectedBossTicketDetail = detail;
      renderBossTicketDetail(detail);
      if (state.latestTickets) {
        renderBossTicketList(state.latestTickets);
      }
      if (state.latestCrew) {
        renderBossActiveCrews(state.latestCrew);
      }
      if (isMobileBossViewport()) {
        setBossMobileView("detail", {
          scroll: scrollToDetail,
          ticketKey: detail.ticket_key || ticketKey,
        });
      } else if (scrollToDetail) {
        scrollBossDesktopDetailIntoView();
      }
    } catch (_err) {
      if (requestSeq !== state.bossTicketRequestSeq) {
        return;
      }
      const notFoundMsg = `Ticket ${ticketKey} was not found in nostromo-tickets.`;
      state.bossDetailFetchError = notFoundMsg;
      if (els.bossTicketsNotice) {
        setNotice(els.bossTicketsNotice, notFoundMsg, false);
      }
    }
  }

  function navigateToBoardArtifact(
    artifactToken,
    { project = "", scrollToPreview = true } = {}
  ) {
    const target = resolveBoardArtifactTarget(artifactToken);
    if (!target) {
      return;
    }
    hideDarkTooltip();
    if (state.bossDialogueModalOpen) {
      closeBossDialogueModal({ restoreFocus: false, preserveNavigation: true });
    }
    if (state.uberAgent && state.uberAgent.open) {
      if (
        typeof isMobileUberViewport === "function" &&
        isMobileUberViewport() &&
        typeof closeUberAgentDrawer === "function"
      ) {
        closeUberAgentDrawer({ restoreFocus: false, preserveNavigation: true });
      } else {
        state.uberAgent.navigatedWhileOpen = true;
      }
    }
    const targetRole = target.role;
    setActiveTab(targetRole, { updateHash: true });
    if (state.agentActiveView) {
      state.agentActiveView[targetRole] = "report";
    }
    const trimmedProject = typeof project === "string" ? project.trim() : "";
    if (trimmedProject) {
      state.selectedArtifactProject[targetRole] = trimmedProject;
    }
    if (targetRole === "boss") {
      state.bossAgentCoreExpanded = true;
      if (els.bossAgentDetails) {
        els.bossAgentDetails.open = true;
      }
    }
    const agentObj =
      state.latestAgents && Array.isArray(state.latestAgents.agents)
        ? state.latestAgents.agents.find((item) => item && item.role === targetRole)
        : null;
    if (agentObj) {
      renderAgentView(agentObj);
    }
    if (scrollToPreview) {
      const agentContainer = els.agentContainers ? els.agentContainers[targetRole] : null;
      const artifactPanel =
        agentContainer && typeof agentContainer.querySelector === "function"
          ? agentContainer.querySelector(".agent-artifact-panel")
          : null;
      const scrollTarget =
        artifactPanel ||
        (targetRole === "boss" ? els.bossAgentDetails : null) ||
        agentContainer ||
        (els.tabPanels ? els.tabPanels[targetRole] : null);
      if (scrollTarget && typeof scrollTarget.scrollIntoView === "function") {
        scrollTarget.scrollIntoView({
          behavior: getScrollBehavior(),
          block: "start",
        });
      }
    }
  }

  function navigateToBossProjectFilter(projectName, statusFilter = "") {
    const trimmedProject = String(projectName || "").trim();
    const trimmedStatus = String(statusFilter || "").trim();
    closeProjectOverviewModal({ restoreFocus: false });
    hideDarkTooltip();
    state.bossTicketProjectFilter = trimmedProject;
    state.bossTicketStatusFilter = trimmedStatus;
    state.bossTicketsExpanded = false;
    setActiveTab("boss", { updateHash: true });
    if (state.latestTickets) {
      renderBossTicketList(state.latestTickets);
      const allTickets = Array.isArray(state.latestTickets.tickets)
        ? state.latestTickets.tickets
        : [];
      const matching = allTickets.filter((t) => {
        if (!t) {
          return false;
        }
        if (trimmedProject && t.project !== trimmedProject) {
          return false;
        }
        if (trimmedStatus && t.status !== trimmedStatus) {
          return false;
        }
        return true;
      });
      const currentMatches = matching.some(
        (t) => String(t.id) === String(state.selectedBossTicketId)
      );
      if (!currentMatches && matching.length > 0) {
        void selectBossTicket(matching[0].id, {
          openMobileDetail: false,
          scrollToDetail: false,
          ticketKey: matching[0].ticket_key || "",
        });
      }
    }
  }

  function renderBossTicketList(ticketsPayload) {
    if (!els.bossTicketList || !els.bossTicketsStatusBar) {
      return;
    }

    const allTickets = Array.isArray(ticketsPayload.tickets) ? ticketsPayload.tickets : [];
    const projectFilter = String(state.bossTicketProjectFilter || "").trim();
    const baseTickets = projectFilter
      ? allTickets.filter((t) => t && t.project === projectFilter)
      : allTickets;

    let totalCount = ticketsPayload.total || 0;
    let byStatus = ticketsPayload.by_status || {};
    if (projectFilter) {
      totalCount = baseTickets.length;
      const scopedCounts = {
        open: 0,
        in_progress: 0,
        in_review: 0,
        blocked: 0,
        done: 0,
      };
      for (const ticket of baseTickets) {
        if (ticket && Object.prototype.hasOwnProperty.call(scopedCounts, ticket.status)) {
          scopedCounts[ticket.status] += 1;
        }
      }
      byStatus = scopedCounts;
    }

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

    const statusBarFrag =
      typeof document.createDocumentFragment === "function"
        ? document.createDocumentFragment()
        : null;
    const statusBarNodes = [];
    const appendStatusNode = (node) => {
      if (statusBarFrag) {
        statusBarFrag.appendChild(node);
      } else {
        statusBarNodes.push(node);
      }
    };
    if (projectFilter) {
      const projectChip = el("button", "boss-project-filter-chip");
      projectChip.type = "button";
      projectChip.setAttribute("data-project-filter", projectFilter);
      const clearTip = `Clear project filter (${projectFilter})`;
      setCustomTooltip(projectChip, clearTip, clearTip);
      projectChip.appendChild(
        el("span", "boss-project-filter-label mono", `Project: ${projectFilter}`)
      );
      const clearIcon = el("span", "boss-project-filter-clear", "×");
      clearIcon.setAttribute("aria-hidden", "true");
      projectChip.appendChild(clearIcon);
      projectChip.addEventListener("click", () => {
        hideDarkTooltip();
        state.bossTicketProjectFilter = "";
        renderBossTicketList(ticketsPayload);
      });
      appendStatusNode(projectChip);
    }

    const statusChoices = [
      { key: "", label: `All (${totalCount})` },
      { key: "open", label: `${formatTicketStatusLabel("open")} (${byStatus.open || 0})` },
      {
        key: "in_progress",
        label: `${formatTicketStatusLabel("in_progress")} (${byStatus.in_progress || 0})`,
      },
      {
        key: "in_review",
        label: `${formatTicketStatusLabel("in_review")} (${byStatus.in_review || 0})`,
      },
      {
        key: "blocked",
        label: `${formatTicketStatusLabel("blocked")} (${byStatus.blocked || 0})`,
      },
      { key: "done", label: `${formatTicketStatusLabel("done")} (${byStatus.done || 0})` },
    ];
    for (const item of statusChoices) {
      const isSelected = state.bossTicketStatusFilter === item.key;
      const btn = el(
        "button",
        `artifact-project-btn${isSelected ? " is-active" : ""}`,
        item.label
      );
      btn.type = "button";
      btn.setAttribute("data-status", item.key);
      btn.setAttribute("aria-pressed", String(isSelected));
      btn.addEventListener("click", () => {
        state.bossTicketStatusFilter = item.key;
        renderBossTicketList(ticketsPayload);
      });
      appendStatusNode(btn);
    }
    if (statusBarFrag) {
      swapChildren(els.bossTicketsStatusBar, statusBarFrag);
    } else {
      swapChildren(els.bossTicketsStatusBar, ...statusBarNodes);
    }

    const statusFiltered = state.bossTicketStatusFilter
      ? allTickets.filter((t) => t.status === state.bossTicketStatusFilter)
      : allTickets;
    const filtered = projectFilter
      ? statusFiltered.filter((t) => t && t.project === projectFilter)
      : statusFiltered;

    const prevListScrollTop =
      typeof els.bossTicketList.scrollTop === "number" &&
      Number.isFinite(els.bossTicketList.scrollTop)
        ? els.bossTicketList.scrollTop
        : 0;
    const prevListScrollLeft =
      typeof els.bossTicketList.scrollLeft === "number" &&
      Number.isFinite(els.bossTicketList.scrollLeft)
        ? els.bossTicketList.scrollLeft
        : 0;

    if (filtered.length === 0) {
      const empty = el("div", "empty-state");
      empty.appendChild(el("span", "badge badge-neutral", "Empty"));
      empty.appendChild(
        el(
          "span",
          "empty-state-title",
          ticketsPayload.status === "unavailable"
            ? "Ticket service is currently offline."
            : "No tickets match this status filter."
        )
      );
      swapChildren(els.bossTicketList, empty);
      if (els.bossTicketListDisclosure) {
        swapChildren(els.bossTicketListDisclosure);
        els.bossTicketListDisclosure.classList.add("hidden");
      }
      return;
    }

    const ticketsExpanded = Boolean(state.bossTicketsExpanded);
    const visibleTickets = ticketsExpanded
      ? filtered
      : filtered.slice(0, DEFAULT_BOSS_TICKETS_LIMIT);

    const listFrag =
      typeof document.createDocumentFragment === "function"
        ? document.createDocumentFragment()
        : null;
    const listCards = [];
    for (const ticket of visibleTickets) {
      const isSelected = state.selectedBossTicketId === ticket.id;
      const card = el("button", `boss-ticket-card${isSelected ? " is-selected" : ""}`);
      card.type = "button";
      card.setAttribute("role", "listitem");

      const top = el("div", "boss-ticket-card-top");
      const leftMeta = el("div", "boss-dialogue-meta-group");
      leftMeta.appendChild(el("span", "badge badge-info mono", ticket.ticket_key));
      leftMeta.appendChild(
        el(
          "span",
          "boss-ticket-card-meta mono",
          `${ticket.project} · ${formatTicketTypeLabel(ticket.type)}`
        )
      );
      top.appendChild(leftMeta);

      const rightBadges = el("div", "workspace-badges");
      if (Number(ticket.priority || 0) > 0 && String(ticket.status || "").toLowerCase() !== "done") {
        const prioBadge = el("span", "boss-ticket-priority-tag mono", "Bumped ↑");
        setCustomTooltip(prioBadge, "Prioritized #1 in Autopilot queue");
        rightBadges.appendChild(prioBadge);
      }
      const activeRun = findLatestCrewRunForTicket(ticket);
      if (activeRun && activeRun.status === "running") {
        const badgeText = formatTicketCardCrewBadgeLabel(activeRun);
        const livePill = el(
          "span",
          "badge badge-info is-live-running",
          badgeText
        );
        setCustomTooltip(livePill, formatCrewRunLiveTooltip(activeRun), badgeText);
        rightBadges.appendChild(livePill);
      }
      rightBadges.appendChild(
        el(
          "span",
          `badge badge-${ticketStatusVariant(ticket.status)}`,
          formatTicketStatusLabel(ticket.status)
        )
      );
      top.appendChild(rightBadges);

      card.appendChild(top);
      card.appendChild(el("p", "boss-ticket-card-title", ticket.title));
      if (ticket.branch) {
        const branchEl = el("span", "boss-ticket-card-branch mono", ticket.branch);
        setCustomTooltip(branchEl, `Branch: ${ticket.branch}`);
        card.appendChild(branchEl);
      }
      card.addEventListener("click", () => {
        void selectBossTicket(ticket.id, {
          openMobileDetail: true,
          scrollToDetail: true,
          ticketKey: ticket.ticket_key || "",
        });
      });
      if (listFrag) {
        listFrag.appendChild(card);
      } else {
        listCards.push(card);
      }
    }
    if (listFrag) {
      swapChildren(els.bossTicketList, listFrag);
    } else {
      swapChildren(els.bossTicketList, ...listCards);
    }
    if (prevListScrollTop > 0) {
      els.bossTicketList.scrollTop = prevListScrollTop;
    }
    if (prevListScrollLeft > 0) {
      els.bossTicketList.scrollLeft = prevListScrollLeft;
    }

    if (els.bossTicketListDisclosure) {
      if (filtered.length > DEFAULT_BOSS_TICKETS_LIMIT) {
        const metaEl = el(
          "span",
          "panel-meta mono",
          `Showing ${visibleTickets.length} of ${filtered.length} tickets`
        );
        const toggleBtn = el(
          "button",
          "btn-secondary btn-disclosure",
          ticketsExpanded ? "Show fewer" : `Show all ${filtered.length} tickets`
        );
        toggleBtn.type = "button";
        toggleBtn.setAttribute("aria-expanded", String(ticketsExpanded));
        toggleBtn.addEventListener("click", () => {
          state.bossTicketsExpanded = !state.bossTicketsExpanded;
          if (state.latestTickets) {
            renderBossTicketList(state.latestTickets);
          }
        });
        if (typeof document.createDocumentFragment === "function") {
          const discFrag = document.createDocumentFragment();
          discFrag.appendChild(metaEl);
          discFrag.appendChild(toggleBtn);
          swapChildren(els.bossTicketListDisclosure, discFrag);
        } else {
          swapChildren(els.bossTicketListDisclosure, metaEl, toggleBtn);
        }
        els.bossTicketListDisclosure.classList.remove("hidden");
      } else {
        swapChildren(els.bossTicketListDisclosure);
        els.bossTicketListDisclosure.classList.add("hidden");
      }
    }
  }

  function renderBossTicketsOverview(ticketsPayload) {
    if (!ticketsPayload || !els.bossTicketsStatusBadge) {
      return;
    }
    state.bossTicketsOverviewSeq += 1;
    state.latestTickets = ticketsPayload;
    const statusInfo = collectorStatusMeta(ticketsPayload.status);
    setBadge(els.bossTicketsStatusBadge, statusInfo.label, statusInfo.variant);
    if (els.bossTicketsSummary) {
      const nextSummary = formatBossTicketsSummary(ticketsPayload);
      if (els.bossTicketsSummary.textContent !== nextSummary) {
        els.bossTicketsSummary.textContent = nextSummary;
      }
    }
    state.bossDetailFetchError = null;
    setNotice(
      els.bossTicketsNotice,
      ticketsPayload.error,
      ticketsPayload.status === "unavailable"
    );

    renderBossTicketList(ticketsPayload);
    if (!state.isRefreshing && state.latestWorkspaces) {
      renderWorkspaces(state.latestWorkspaces);
    }
    pruneAllStaleLaunchNotices();
    if (state.latestTelemetry) {
      renderOverviewTelemetryKpis(state.latestTelemetry);
    }
    if (state.latestCrew) {
      renderOverviewActiveCrews(state.latestCrew);
      renderBossActiveCrews(state.latestCrew);
    }

    const pendingDeepLinkKey = state.pendingDeepLinkTicketKey;
    if (pendingDeepLinkKey) {
      state.pendingDeepLinkTicketKey = null;
      void navigateToTicketKey(pendingDeepLinkKey, {
        updateHash: true,
        scrollToDetail: true,
        pushHistory: false,
      });
      return;
    }

    const allTickets = Array.isArray(ticketsPayload.tickets) ? ticketsPayload.tickets : [];
    if (allTickets.length === 0) {
      state.bossTicketRequestSeq += 1;
      state.selectedBossTicketId = null;
      state.selectedBossTicketDetail = null;
      renderBossTicketDetail(null);
      if (state.bossMobileView === "detail") {
        setBossMobileView("list");
      }
      return;
    }

    const hadSelectedTicket =
      state.selectedBossTicketId !== null && state.selectedBossTicketId !== undefined;
    const stillExists = allTickets.some(
      (t) => String(t.id) === String(state.selectedBossTicketId)
    );
    if (!stillExists) {
      if (hadSelectedTicket && state.bossMobileView === "detail") {
        setBossMobileView("list");
      }
      const preferred = allTickets.find((t) => t.status === "open") || allTickets[0];
      void selectBossTicket(preferred.id, {
        openMobileDetail: false,
        scrollToDetail: false,
        ticketKey: preferred.ticket_key || "",
      });
    } else if (state.activeTab === "boss" && state.selectedBossTicketId !== null) {
      void selectBossTicket(state.selectedBossTicketId, {
        openMobileDetail: false,
        scrollToDetail: false,
      });
    }
  }

  async function handleBossDialogueSubmit(event) {
    event.preventDefault();
    if (
      !state.selectedBossTicketDetail ||
      String(state.selectedBossTicketDetail.id) !== String(state.selectedBossTicketId)
    ) {
      return;
    }
    setNotice(els.bossDialogueError, null);
    const content = els.bossDialogueInput.value;
    if (!content.trim()) {
      setNotice(els.bossDialogueError, "Dialogue message cannot be empty.", true);
      setBossComposerMode("write");
      els.bossDialogueInput.focus();
      return;
    }
    const targetTicketId = String(state.selectedBossTicketDetail.id);
    const role =
      els.bossDialogueRole && els.bossDialogueRole.value === "boss" ? "boss" : "user";
    els.bossDialogueSubmitBtn.disabled = true;
    try {
      const response = await fetch(
        `/api/tickets/${encodeURIComponent(targetTicketId)}/dialogue`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
          },
          body: JSON.stringify({ role, content }),
        }
      );
      if (!response.ok) {
        throw new Error(`Failed to send dialogue message (HTTP ${response.status})`);
      }
      const entry = await response.json();
      if (
        !state.selectedBossTicketDetail ||
        String(state.selectedBossTicketDetail.id) !== targetTicketId
      ) {
        return;
      }
      els.bossDialogueInput.value = "";
      setBossComposerMode("write");
      state.selectedBossTicketDetail = {
        ...state.selectedBossTicketDetail,
        updated_at: entry.created_at,
        context: [...(state.selectedBossTicketDetail.context || []), entry],
      };
      state.bossDialoguePendingScrollBehavior = { type: "anchor-bottom" };
      renderBossTicketDetail(state.selectedBossTicketDetail);
    } catch (err) {
      if (String(state.selectedBossTicketId) !== targetTicketId) {
        return;
      }
      const message = err instanceof Error ? err.message : "Failed to post dialogue message";
      setNotice(els.bossDialogueError, message, true);
    } finally {
      els.bossDialogueSubmitBtn.disabled = false;
    }
  }

  const BOSS_TICKET_HASH_RE = /^boss\/(tkt-\d+)\/?$/i;

  function parseHashRoute(rawHashValue = window.location.hash) {
    const raw = String(rawHashValue || "")
      .replace(/^#/, "")
      .trim();
    const lower = raw.toLowerCase();
    if (VALID_TABS.has(lower)) {
      return { tab: lower, ticketKey: null };
    }
    const ticketMatch = BOSS_TICKET_HASH_RE.exec(raw);
    if (ticketMatch) {
      return { tab: "boss", ticketKey: ticketMatch[1].toUpperCase() };
    }
    return { tab: "overview", ticketKey: null };
  }

  function syncUrlHash(nextHash, { push = false } = {}) {
    if (
      typeof window !== "undefined" &&
      window.location &&
      window.history &&
      window.location.hash !== nextHash
    ) {
      if (state.uberAgent && state.uberAgent.open) {
        state.uberAgent.navigatedWhileOpen = true;
      }
      if (
        push &&
        !(state.uberAgent && state.uberAgent.open) &&
        typeof window.history.pushState === "function"
      ) {
        try {
          const prevState =
            window.history.state && typeof window.history.state === "object"
              ? window.history.state
              : {};
          window.history.pushState({ ...prevState, __hqTab: nextHash }, "", nextHash);
          return;
        } catch (_pushErr) {
          // fallback to replaceState
        }
      }
      if (typeof window.history.replaceState === "function") {
        window.history.replaceState(null, "", nextHash);
      }
    }
  }

  function setActiveTab(
    tabId,
    { focusTab = false, updateHash = true, pushHistory = false } = {}
  ) {
    hideDarkTooltip();
    const resolved = VALID_TABS.has(tabId) ? tabId : "overview";
    const prevTab = state.activeTab;
    const isTabSwitch = prevTab !== resolved;
    state.activeTab = resolved;
    if (resolved !== "boss" || updateHash) {
      state.pendingDeepLinkTicketKey = null;
    }

    const resetPreviewsInRoot = (root) => {
      if (!root) {
        return;
      }
      if (typeof root.querySelectorAll === "function") {
        for (const preview of Array.from(root.querySelectorAll(".artifact-preview"))) {
          if (preview) {
            preview.scrollTop = 0;
            preview.scrollLeft = 0;
          }
        }
      } else if (typeof root.querySelector === "function") {
        const preview = root.querySelector(".artifact-preview");
        if (preview) {
          preview.scrollTop = 0;
          preview.scrollLeft = 0;
        }
      }
    };

    if (isTabSwitch) {
      // Preserve activity timeline scrollLeft before hiding Overview (display: none resets DOM scrollLeft to 0)
      if (
        prevTab === "overview" &&
        els.timelineScroller &&
        typeof els.timelineScroller.clientWidth === "number" &&
        els.timelineScroller.clientWidth > 0 &&
        typeof els.timelineScroller.scrollLeft === "number" &&
        Number.isFinite(els.timelineScroller.scrollLeft)
      ) {
        state.timeline.savedScrollLeft = els.timelineScroller.scrollLeft;
      }
      // Preserve live workload viewport scrollTop before hiding the previous tab panel
      if (state.workloadScrollTop) {
        if (
          prevTab === "overview" &&
          els.workloadsList &&
          typeof els.workloadsList.scrollTop === "number" &&
          Number.isFinite(els.workloadsList.scrollTop) &&
          els.workloadsList.scrollTop > 0
        ) {
          state.workloadScrollTop.overview = els.workloadsList.scrollTop;
        } else if (prevTab && els.agentContainers && els.agentContainers[prevTab]) {
          const prevAgentContainer = els.agentContainers[prevTab];
          const prevActivityPanel =
            typeof prevAgentContainer.querySelector === "function"
              ? prevAgentContainer.querySelector(".agent-activity-panel")
              : null;
          const prevWlList =
            prevActivityPanel && !prevActivityPanel.hidden && typeof prevActivityPanel.querySelector === "function"
              ? prevActivityPanel.querySelector(".agent-workloads-list")
              : null;
          if (
            prevWlList &&
            typeof prevWlList.scrollTop === "number" &&
            Number.isFinite(prevWlList.scrollTop) &&
            prevWlList.scrollTop > 0
          ) {
            state.workloadScrollTop[prevTab] = prevWlList.scrollTop;
          }
        }
      }
      resetPreviewsInRoot(els.tabPanels ? els.tabPanels[prevTab] : null);
      if (els.agentContainers && els.agentContainers[prevTab] && els.agentContainers[prevTab] !== (els.tabPanels && els.tabPanels[prevTab])) {
        resetPreviewsInRoot(els.agentContainers[prevTab]);
      }
    }

    for (const btn of els.tabButtons) {
      const isSelected = btn.dataset.tab === resolved;
      btn.classList.toggle("is-active", isSelected);
      btn.setAttribute("aria-selected", String(isSelected));
      btn.tabIndex = isSelected ? 0 : -1;
      if (isSelected && focusTab) {
        btn.focus();
      }
      if (
        isSelected &&
        btn.parentNode &&
        typeof btn.parentNode.scrollWidth === "number" &&
        typeof btn.parentNode.clientWidth === "number" &&
        btn.parentNode.scrollWidth > btn.parentNode.clientWidth &&
        typeof btn.offsetLeft === "number" &&
        typeof btn.offsetWidth === "number"
      ) {
        const bar = btn.parentNode;
        const leftEdge = btn.offsetLeft;
        const rightEdge = leftEdge + btn.offsetWidth;
        if (leftEdge < bar.scrollLeft) {
          bar.scrollLeft = Math.max(0, leftEdge - 8);
        } else if (rightEdge > bar.scrollLeft + bar.clientWidth) {
          bar.scrollLeft = Math.max(0, rightEdge - bar.clientWidth + 8);
        }
      }
    }

    for (const [id, panel] of Object.entries(els.tabPanels)) {
      if (!panel) {
        continue;
      }
      const isVisible = id === resolved;
      panel.classList.toggle("hidden", !isVisible);
      panel.hidden = !isVisible;
    }

    if (isTabSwitch) {
      if (resolved !== "boss" && state.bossDialogueModalOpen) {
        closeBossDialogueModal({ restoreFocus: false, preserveNavigation: true });
      }
      resetPreviewsInRoot(els.tabPanels ? els.tabPanels[resolved] : null);
      if (els.agentContainers && els.agentContainers[resolved] && els.agentContainers[resolved] !== (els.tabPanels && els.tabPanels[resolved])) {
        resetPreviewsInRoot(els.agentContainers[resolved]);
      }
      if (resolved === "boss" && els.bossDialogueThread) {
        els.bossDialogueThread.scrollTop = 0;
        els.bossDialogueThread.scrollLeft = 0;
      }
    }

    if (resolved === "boss") {
      if (state.bossDialogueNeedsAnchorOnTabShow && els.bossDialogueViewport) {
        const vpMetrics = getBossDialogueScrollMetrics(els.bossDialogueViewport);
        if (vpMetrics.hasLayoutMetrics) {
          state.bossDialogueNeedsAnchorOnTabShow = false;
          scrollBossDialogueToBottom(els.bossDialogueViewport, { smooth: false });
        }
      }
      updateBossDialogueJumpLatest();
      const graphEl = els.bossWorkflowGraph || document.getElementById("boss-workflow-graph");
      scheduleWorkflowBounceAlignment(graphEl);
    }

    if (typeof updateUberContextPill === "function") {
      updateUberContextPill();
    }

    if (resolved === "overview") {
      if (els.timelineScroller && state.timeline.data) {
        const scrollerW =
          typeof els.timelineScroller.clientWidth === "number"
            ? els.timelineScroller.clientWidth
            : 0;
        const needsRelayout =
          state.timeline.needsRender ||
          (scrollerW > 0 && state.timeline.lastRenderedClientWidth !== scrollerW);
        const restoreTarget = state.timeline.pinnedToLive
          ? undefined
          : state.timeline.savedScrollLeft;
        if (needsRelayout) {
          renderActivityTimeline(state.timeline.data, {
            preserveScroll: true,
            targetScrollLeft: restoreTarget,
          });
        } else if (scrollerW > 0) {
          const maxScroll = getTimelineMaxScrollLeft();
          const nextLeft = state.timeline.pinnedToLive
            ? state.timeline.zoom > 1
              ? maxScroll
              : 0
            : Math.max(0, Math.min(maxScroll, state.timeline.savedScrollLeft || 0));
          state.timeline.programmaticScroll = true;
          try {
            els.timelineScroller.scrollLeft = nextLeft;
            state.timeline.savedScrollLeft = nextLeft;
          } finally {
            state.timeline.programmaticScroll = false;
          }
          updateTimelineNowButtonState();
        }
      }
      if (typeof tickWorkloadExitedAges === "function") {
        tickWorkloadExitedAges();
      }
      if (
        els.workloadsList &&
        state.workloadScrollTop &&
        typeof state.workloadScrollTop.overview === "number" &&
        state.workloadScrollTop.overview > 0
      ) {
        els.workloadsList.scrollTop = state.workloadScrollTop.overview;
      }
    } else if (typeof updateMountedAgentWorkloadViewport === "function") {
      updateMountedAgentWorkloadViewport(resolved);
    }
    if (typeof syncWorkloadAgeTicker === "function") {
      syncWorkloadAgeTicker();
    }

    if (updateHash) {
      syncUrlHash(`#${resolved}`, { push: Boolean(pushHistory && isTabSwitch) });
    }
  }

  function resolveInitialTabFromHash() {
    const route = parseHashRoute();
    if (route.ticketKey) {
      state.pendingDeepLinkTicketKey = route.ticketKey;
      syncUrlHash(`#boss/${route.ticketKey}`);
    }
    return route.tab;
  }

  function updateOverallHealth(dashboard) {
    const statuses = [
      dashboard.metrics.status,
      dashboard.workspaces.status,
      dashboard.telemetry.status,
      dashboard.workloads.status,
    ];
    if (dashboard.agents && dashboard.agents.status) {
      statuses.push(dashboard.agents.status);
    }
    if (statuses.every((s) => s === "ok")) {
      setBadge(els.overallHealthBadge, "Healthy", "ok");
    } else if (statuses.every((s) => s === "unavailable")) {
      setBadge(els.overallHealthBadge, "Unavailable", "danger");
    } else {
      setBadge(els.overallHealthBadge, "Degraded", "warn");
    }
  }

  function buildTelemetryQuery() {
    const params = new URLSearchParams();
    if (state.filters.project) {
      params.set("project", state.filters.project);
    }
    if (state.filters.role) {
      params.set("role", state.filters.role);
    }
    if (state.filters.crew) {
      params.set("crew", state.filters.crew);
    }
    if (state.filters.status) {
      params.set("status", state.filters.status);
    }
    const qs = params.toString();
    return qs ? `?${qs}` : "";
  }

  async function refreshDashboard() {
    if (state.isRefreshing) {
      return;
    }
    state.isRefreshing = true;
    els.refreshBtn.disabled = true;
    els.refreshBtn.classList.add("is-refreshing");

    const overviewSeqBeforeFetch = state.bossTicketsOverviewSeq;
    const autopilotSeqBeforeFetch = state.autopilotMutationSeq;
    const autopilotBusyBeforeFetch = state.autopilotBusy;
    const crewLaunchSeqBeforeFetch = state.bossCrewLaunchSeq;

    try {
      const response = await fetch(`/api/dashboard${buildTelemetryQuery()}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error(`Dashboard request failed with HTTP ${response.status}`);
      }
      const data = await response.json();

      setNotice(els.globalErrorBanner, null);
      els.lastUpdated.textContent = formatTimestamp(data.generated_at);
      els.lastUpdated.setAttribute("datetime", data.generated_at || "");
      state.latestDashboardGeneratedAt = data.generated_at || null;
      const ticketsFresh = overviewSeqBeforeFetch === state.bossTicketsOverviewSeq;
      if (ticketsFresh) {
        state.latestTickets = data.tickets || null;
      }

      const crewFresh = crewLaunchSeqBeforeFetch === state.bossCrewLaunchSeq;
      if (crewFresh) {
        state.latestCrew = data.crew || null;
      }
      const autopilotFresh =
        Boolean(data.autopilot) &&
        !autopilotBusyBeforeFetch &&
        !state.autopilotBusy &&
        autopilotSeqBeforeFetch === state.autopilotMutationSeq;
      if (autopilotFresh) {
        state.latestAutopilot = data.autopilot;
        if (data.autopilot.sweep_running || data.autopilot.paused) {
          clearAutopilotTriggeredTimer();
        }
      }

      const scrollSnap =
        typeof snapshotScrollPositions === "function" ? snapshotScrollPositions() : null;

      updateOverallHealth(data);
      if (data.power_profile) {
        state.powerProfile = data.power_profile;
      }
      renderMetrics(data.metrics);
      renderWorkspaces(data.workspaces);
      renderTelemetry(data.telemetry);
      renderWorkloads(data.workloads);
      if (data.services !== undefined) {
        renderLocalServices(data.services);
      }
      if (data.containers !== undefined) {
        renderContainers(data.containers);
      }
      renderAgents(data.agents);
      if (crewFresh) {
        renderCrewRuns(data.crew);
      }
      if (autopilotFresh) {
        renderAutopilotControls(data.autopilot);
      }
      if (ticketsFresh) {
        renderBossTicketsOverview(data.tickets);
      }
      renderFooter(data);
      if (scrollSnap && typeof restoreScrollPositions === "function") {
        restoreScrollPositions(scrollSnap);
      }
      if (typeof updateUberContextPill === "function") {
        updateUberContextPill();
      }
      if (
        els.uberAgentDrawer &&
        els.uberAgentToggleBtn &&
        typeof fetchUberAgentState === "function"
      ) {
        void fetchUberAgentState({ silent: true });
      }
      if (els.overviewTimeline && typeof fetchTimeline === "function") {
        void fetchTimeline({ silent: true });
      }
      if (els.localServicesBody && typeof fetchLocalServices === "function") {
        void fetchLocalServices();
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to refresh dashboard data";
      setNotice(els.globalErrorBanner, message, true);
      setBadge(els.overallHealthBadge, "Unavailable", "danger");
      if (els.footerGitCommit && els.footerGitCommit.textContent === "—") {
        els.footerGitCommit.textContent = "N/A";
      }
      if (els.footerHostUptime && els.footerHostUptime.textContent === "—") {
        els.footerHostUptime.textContent = "N/A";
      }
    } finally {
      state.isRefreshing = false;
      els.refreshBtn.disabled = false;
      els.refreshBtn.classList.remove("is-refreshing");
    }
  }

  async function refreshTelemetryOnly() {
    try {
      const response = await fetch(`/api/telemetry${buildTelemetryQuery()}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error(`Telemetry filter request failed with HTTP ${response.status}`);
      }
      const telemetry = await response.json();
      const scrollSnap =
        typeof snapshotScrollPositions === "function" ? snapshotScrollPositions() : null;
      setNotice(els.globalErrorBanner, null);
      renderTelemetry(telemetry);
      if (scrollSnap && typeof restoreScrollPositions === "function") {
        restoreScrollPositions(scrollSnap);
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to filter telemetry";
      setNotice(els.globalErrorBanner, message, true);
    }
  }

  function stopAutoRefresh() {
    if (state.refreshTimerId !== null) {
      window.clearInterval(state.refreshTimerId);
      state.refreshTimerId = null;
    }
  }

  function syncLiveRefreshUi() {
    const isLive = Boolean(state.autoRefreshEnabled && state.intervalSeconds > 0);
    const resumeSeconds =
      state.lastActiveIntervalSeconds > 0 ? state.lastActiveIntervalSeconds : 15;

    if (els.liveRefreshPill) {
      els.liveRefreshPill.classList.toggle("is-live", isLive);
      els.liveRefreshPill.classList.toggle("is-paused", !isLive);
    }
    if (els.liveRefreshToggle) {
      els.liveRefreshToggle.setAttribute("aria-pressed", isLive ? "true" : "false");
      const toggleTip = isLive
        ? "Pause auto-refresh"
        : `Resume auto-refresh (${resumeSeconds}s)`;
      setCustomTooltip(els.liveRefreshToggle, toggleTip, toggleTip);
    }
    if (els.liveRefreshLabel) {
      els.liveRefreshLabel.textContent = isLive ? "Live" : "Paused";
    }
    if (els.refreshInterval) {
      els.refreshInterval.value = isLive ? String(state.intervalSeconds) : "0";
    }
  }

  function applyAutoRefreshSchedule() {
    syncLiveRefreshUi();
    stopAutoRefresh();
    if (state.autoRefreshEnabled && state.intervalSeconds > 0) {
      state.refreshTimerId = window.setInterval(() => {
        void refreshDashboard();
      }, state.intervalSeconds * 1000);
    }
  }

  function toggleLiveRefresh() {
    if (state.autoRefreshEnabled && state.intervalSeconds > 0) {
      state.lastActiveIntervalSeconds = state.intervalSeconds;
      state.autoRefreshEnabled = false;
      state.intervalSeconds = 0;
    } else {
      const resumeSeconds =
        state.lastActiveIntervalSeconds > 0 ? state.lastActiveIntervalSeconds : 15;
      state.intervalSeconds = resumeSeconds;
      state.lastActiveIntervalSeconds = resumeSeconds;
      state.autoRefreshEnabled = true;
    }
    applyAutoRefreshSchedule();
  }

  function setRefreshIntervalSeconds(rawSeconds) {
    const seconds = Number(rawSeconds);
    if (Number.isFinite(seconds) && seconds > 0) {
      state.intervalSeconds = seconds;
      state.lastActiveIntervalSeconds = seconds;
      state.autoRefreshEnabled = true;
    } else {
      if (state.intervalSeconds > 0) {
        state.lastActiveIntervalSeconds = state.intervalSeconds;
      } else if (state.lastActiveIntervalSeconds <= 0) {
        state.lastActiveIntervalSeconds = 15;
      }
      state.intervalSeconds = 0;
      state.autoRefreshEnabled = false;
    }
    applyAutoRefreshSchedule();
  }

  function isEditableElement(node) {
    if (!node || typeof node !== "object") {
      return false;
    }
    const element = node.nodeType === 1 ? node : node.parentElement;
    if (!element || element.nodeType !== 1) {
      return false;
    }
    const tagName = typeof element.tagName === "string" ? element.tagName.toUpperCase() : "";
    if (tagName === "INPUT" || tagName === "SELECT" || tagName === "TEXTAREA") {
      return true;
    }
    if (typeof element.closest === "function" && element.closest("input, select, textarea")) {
      return true;
    }
    return element.isContentEditable === true;
  }

  function handleUberAgentGlobalShortcut(event) {
    if (
      !event ||
      event.defaultPrevented ||
      event.isComposing ||
      event.keyCode === 229 ||
      !els.uberAgentDrawer ||
      !els.uberAgentToggleBtn
    ) {
      return false;
    }
    const lowerKey = typeof event.key === "string" ? event.key.toLowerCase() : "";
    const isCtrlShiftK =
      (event.ctrlKey || event.metaKey) && event.shiftKey && !event.altKey && lowerKey === "k";
    const isAltA =
      event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey && lowerKey === "a";
    if (isCtrlShiftK || isAltA) {
      if (typeof event.preventDefault === "function") {
        event.preventDefault();
      }
      toggleUberAgentDrawer();
      return true;
    }
    return false;
  }

  function handleGlobalKeydown(event) {
    if (
      typeof handleUberAgentGlobalShortcut === "function" &&
      handleUberAgentGlobalShortcut(event)
    ) {
      return;
    }

    if (event && event.key === "Escape") {
      hideDarkTooltip();
      if (state && state.boardLightbox && state.boardLightbox.open) {
        closeBoardScreenshotLightbox({ restoreFocus: true });
        return;
      }
      if (state && state.uberAgent && state.uberAgent.lightboxOpen) {
        closeUberLightbox({ restoreFocus: true });
        return;
      }
      if (state && state.uberAgent && state.uberAgent.open) {
        if (state.uberAgent.resetConfirmOpen) {
          setUberResetConfirmOpen(false, { restoreFocus: true });
          return;
        }
        closeUberAgentDrawer({ restoreFocus: true });
        return;
      }
      if (typeof secAuditUi !== "undefined" && secAuditUi && secAuditUi.modalOpen) {
        closeSecurityAuditModal({ restoreFocus: true });
        return;
      }
      if (state && state.designStudio && state.designStudio.open) {
        closeDesignStudioModal({ restoreFocus: true });
        return;
      }
      if (state && state.bossDialogueModalOpen) {
        closeBossDialogueModal({ restoreFocus: true });
        return;
      }
      if (state && state.metricsReportModalOpen) {
        closeMetricsReportModal({ restoreFocus: true });
        return;
      }
      if (state && state.archivedProjectsModalOpen) {
        closeArchivedProjectsModal({ restoreFocus: true });
        return;
      }
      if (state && state.projectModalOpen) {
        closeProjectOverviewModal({ restoreFocus: true });
        return;
      }
      if (
        state &&
        state.bossRerunDoneConfirmTicketId !== null &&
        state.bossRerunDoneConfirmTicketId !== undefined &&
        typeof closeBossRerunDoneConfirm === "function"
      ) {
        closeBossRerunDoneConfirm({ restoreFocus: true });
      }
      return;
    }
    if (state && state.boardLightbox && state.boardLightbox.open) {
      if (event && event.key === "ArrowLeft") {
        stepBoardScreenshotLightbox(-1);
      } else if (event && event.key === "ArrowRight") {
        stepBoardScreenshotLightbox(1);
      }
      return;
    }
    if (
      state &&
      (state.projectModalOpen ||
        state.bossDialogueModalOpen ||
        state.metricsReportModalOpen ||
        state.archivedProjectsModalOpen ||
        (state.designStudio && state.designStudio.open))
    ) {
      return;
    }
    if (
      !event ||
      event.defaultPrevented ||
      event.isComposing ||
      event.keyCode === 229 ||
      event.repeat ||
      event.ctrlKey ||
      event.metaKey ||
      event.altKey
    ) {
      return;
    }
    if (typeof event.key !== "string" || event.key.toLowerCase() !== "r") {
      return;
    }
    if (isEditableElement(event.target) || isEditableElement(document.activeElement)) {
      return;
    }
    if (!els.refreshBtn || els.refreshBtn.disabled || state.isRefreshing) {
      return;
    }
    event.preventDefault();
    els.refreshBtn.click();
  }

  let modalWindowsInitialized = false;
  let lastModalWindowInteractAt = 0;

  function initDraggableResizableModals() {
    if (
      modalWindowsInitialized ||
      typeof window === "undefined" ||
      typeof document === "undefined" ||
      typeof document.querySelector !== "function" ||
      typeof window.addEventListener !== "function"
    ) {
      return;
    }

    const modalConfigs = [
      {
        dialogSelector: "#project-overview-modal",
        headerSelector: ".project-modal-header",
        closeSelector: "#project-modal-close",
      },
      {
        dialogSelector: "#archived-projects-modal",
        headerSelector: ".project-modal-header",
        closeSelector: "#archived-projects-close",
      },
      {
        dialogSelector: "#metrics-report-modal",
        headerSelector: ".project-modal-header",
        closeSelector: "#metrics-report-close",
      },
      {
        dialogSelector: "#sec-audit-modal",
        headerSelector: ".project-modal-header",
        closeSelector: "#sec-audit-close",
      },
      {
        dialogSelector: "#boss-dialogue-modal",
        headerSelector: ".boss-dialogue-modal-header",
        closeSelector: "#boss-dialogue-modal-close",
      },
      {
        dialogSelector: "#board-screenshot-lightbox .board-lightbox-dialog",
        headerSelector: ".board-lightbox-header",
        closeSelector: "#board-lightbox-close",
      },
    ];

    const managedDialogs = [];
    const directions = ["n", "s", "e", "w", "ne", "nw", "se", "sw"];

    const isDesktopViewport = () => {
      const vw = Number(window.innerWidth) || 0;
      return vw > 640;
    };

    const isInteractiveTarget = (target) => {
      if (!target || typeof target.closest !== "function") {
        return false;
      }
      return Boolean(
        target.closest("button, a, input, select, textarea, [role='button'], .modal-resize-handle")
      );
    };

    const makeWindowMaxSvg = (isMaximized) => {
      const svg = document.createElementNS ? document.createElementNS(SVG_NS, "svg") : null;
      if (!svg) {
        return null;
      }
      svg.setAttribute("width", "14");
      svg.setAttribute("height", "14");
      svg.setAttribute("viewBox", "0 0 16 16");
      svg.setAttribute("fill", "none");
      svg.setAttribute("aria-hidden", "true");
      const path = document.createElementNS(SVG_NS, "path");
      path.setAttribute("stroke", "currentColor");
      path.setAttribute("stroke-width", "1.5");
      path.setAttribute("stroke-linecap", "round");
      path.setAttribute("stroke-linejoin", "round");
      if (isMaximized) {
        path.setAttribute("d", "M6 2.5H13.5V10M2.5 6H10V13.5H2.5Z");
      } else {
        path.setAttribute("d", "M2.5 6V2.5H6M10 2.5H13.5V6M13.5 10V13.5H10M6 13.5H2.5V10");
      }
      svg.appendChild(path);
      return svg;
    };

    const updateMaxButtonVisual = (btn, isMaximized) => {
      if (!btn) return;
      btn.setAttribute("aria-label", isMaximized ? "Restore window size" : "Maximize window");
      btn.setAttribute(
        "data-tooltip",
        isMaximized
          ? "Restore window size (or double-click header)"
          : "Maximize window (or double-click header)"
      );
      btn.setAttribute("aria-pressed", isMaximized ? "true" : "false");
      clearNode(btn);
      const svg = makeWindowMaxSvg(isMaximized);
      if (svg) {
        btn.appendChild(svg);
      } else {
        btn.textContent = isMaximized ? "❐" : "⤢";
      }
    };

    const applyFloatingGeometry = (dialog, rect) => {
      dialog.classList.add("is-window-floating");
      dialog.style.left = `${Math.round(rect.left)}px`;
      dialog.style.top = `${Math.round(rect.top)}px`;
      dialog.style.width = `${Math.round(rect.width)}px`;
      dialog.style.height = `${Math.round(rect.height)}px`;
    };

    const clampFloatingDialogToViewport = (dialog) => {
      if (!dialog) {
        return;
      }
      if (!isDesktopViewport()) {
        dialog.classList.remove("is-window-dragging", "is-window-resizing");
        return;
      }
      if (!dialog.classList.contains("is-window-floating")) {
        return;
      }
      if (typeof dialog.getBoundingClientRect !== "function") {
        return;
      }
      const rect = dialog.getBoundingClientRect();
      if (!rect || rect.width <= 0 || rect.height <= 0) {
        return;
      }
      const vw = Number(window.innerWidth) || 1280;
      const vh = Number(window.innerHeight) || 720;
      const minW = Math.min(360, Math.max(240, vw - 24));
      const minH = Math.min(260, Math.max(200, vh - 24));
      const width = Math.min(Math.max(rect.width, minW), vw - 16);
      const height = Math.min(Math.max(rect.height, minH), vh - 16);
      const maxLeft = Math.max(8, vw - width - 8);
      const clampedLeft = Math.min(Math.max(rect.left, 8), maxLeft);
      const clampedTop = Math.min(Math.max(rect.top, 8), Math.max(8, vh - Math.min(height, 120)));
      applyFloatingGeometry(dialog, {
        left: clampedLeft,
        top: clampedTop,
        width,
        height,
      });
    };

    const toggleDialogMaximize = (dialog, maxBtn) => {
      if (!dialog || !isDesktopViewport()) {
        return;
      }
      const nextMax = !dialog.classList.contains("is-window-maximized");
      if (nextMax) {
        dialog.classList.add("is-window-maximized");
      } else {
        dialog.classList.remove("is-window-maximized");
        clampFloatingDialogToViewport(dialog);
      }
      updateMaxButtonVisual(maxBtn, nextMax);
    };

    for (const cfg of modalConfigs) {
      const dialog = document.querySelector(cfg.dialogSelector);
      if (
        !dialog ||
        typeof dialog.querySelector !== "function" ||
        typeof dialog.getBoundingClientRect !== "function" ||
        typeof dialog.appendChild !== "function"
      ) {
        continue;
      }
      const header = dialog.querySelector(cfg.headerSelector);
      if (!header || typeof header.addEventListener !== "function") {
        continue;
      }

      header.classList.add("is-window-draggable");
      managedDialogs.push(dialog);

      // Inject Maximize / Restore button right before Close button
      let maxBtn = null;
      const closeBtn = dialog.querySelector(cfg.closeSelector);
      if (closeBtn && closeBtn.parentNode && typeof closeBtn.parentNode.insertBefore === "function") {
        maxBtn = el("button", "btn-icon-ghost modal-window-max-btn");
        maxBtn.type = "button";
        updateMaxButtonVisual(maxBtn, false);
        maxBtn.addEventListener("click", (event) => {
          if (event && typeof event.stopPropagation === "function") {
            event.stopPropagation();
          }
          toggleDialogMaximize(dialog, maxBtn);
        });
        closeBtn.parentNode.insertBefore(maxBtn, closeBtn);
      }

      // Double-click header toggles maximize / restore
      header.addEventListener("dblclick", (event) => {
        if (!isDesktopViewport() || isInteractiveTarget(event && event.target)) {
          return;
        }
        toggleDialogMaximize(dialog, maxBtn);
      });

      // Drag by header
      header.addEventListener("pointerdown", (event) => {
        if (
          !event ||
          event.button !== 0 ||
          !isDesktopViewport() ||
          dialog.classList.contains("is-window-maximized") ||
          isInteractiveTarget(event.target)
        ) {
          return;
        }

        const startX = event.clientX;
        const startY = event.clientY;
        const startRect = dialog.getBoundingClientRect();
        let moved = false;

        const onPointerMove = (moveEvent) => {
          const dx = moveEvent.clientX - startX;
          const dy = moveEvent.clientY - startY;
          if (!moved && Math.abs(dx) < 3 && Math.abs(dy) < 3) {
            return;
          }
          if (!moved) {
            moved = true;
            dialog.classList.add("is-window-dragging");
            if (document.body) {
              document.body.classList.add("is-modal-window-interacting");
            }
          }
          const vw = Number(window.innerWidth) || 1280;
          const vh = Number(window.innerHeight) || 720;
          const nextLeft = Math.min(
            Math.max(startRect.left + dx, 96 - startRect.width),
            vw - 96
          );
          const nextTop = Math.min(Math.max(startRect.top + dy, 8), Math.max(8, vh - 52));
          applyFloatingGeometry(dialog, {
            left: nextLeft,
            top: nextTop,
            width: startRect.width,
            height: startRect.height,
          });
        };

        const finishDrag = () => {
          window.removeEventListener("pointermove", onPointerMove);
          window.removeEventListener("pointerup", finishDrag);
          window.removeEventListener("pointercancel", finishDrag);
          dialog.classList.remove("is-window-dragging");
          if (document.body) {
            document.body.classList.remove("is-modal-window-interacting");
          }
          if (moved) {
            lastModalWindowInteractAt = Date.now();
          }
        };

        window.addEventListener("pointermove", onPointerMove);
        window.addEventListener("pointerup", finishDrag);
        window.addEventListener("pointercancel", finishDrag);
      });

      // Inject 8-way resize handles
      for (const dir of directions) {
        const handle = el("div", `modal-resize-handle modal-resize-${dir}`);
        handle.setAttribute("data-resize-dir", dir);
        handle.setAttribute("aria-hidden", "true");
        handle.addEventListener("pointerdown", (event) => {
          if (
            !event ||
            event.button !== 0 ||
            !isDesktopViewport() ||
            dialog.classList.contains("is-window-maximized")
          ) {
            return;
          }
          if (typeof event.preventDefault === "function") {
            event.preventDefault();
          }
          if (typeof event.stopPropagation === "function") {
            event.stopPropagation();
          }

          const startX = event.clientX;
          const startY = event.clientY;
          const startRect = dialog.getBoundingClientRect();
          let moved = false;

          dialog.classList.add("is-window-resizing");
          if (document.body) {
            document.body.classList.add("is-modal-window-interacting");
          }

          const onPointerMove = (moveEvent) => {
            const dx = moveEvent.clientX - startX;
            const dy = moveEvent.clientY - startY;
            if (!moved && Math.abs(dx) < 2 && Math.abs(dy) < 2) {
              return;
            }
            moved = true;

            const vw = Number(window.innerWidth) || 1280;
            const vh = Number(window.innerHeight) || 720;
            const margin = 8;
            const minW = Math.min(360, Math.max(240, vw - 24));
            const minH = Math.min(260, Math.max(200, vh - 24));

            let left = startRect.left;
            let top = startRect.top;
            let width = startRect.width;
            let height = startRect.height;

            if (dir.includes("e")) {
              const maxW = Math.max(minW, vw - margin - startRect.left);
              width = Math.min(Math.max(startRect.width + dx, minW), maxW);
            }
            if (dir.includes("s")) {
              const maxH = Math.max(minH, vh - margin - startRect.top);
              height = Math.min(Math.max(startRect.height + dy, minH), maxH);
            }
            if (dir.includes("w")) {
              const rightEdge = startRect.left + startRect.width;
              const clampedLeft = Math.min(
                Math.max(startRect.left + dx, margin),
                rightEdge - minW
              );
              left = clampedLeft;
              width = rightEdge - clampedLeft;
            }
            if (dir.includes("n")) {
              const bottomEdge = startRect.top + startRect.height;
              const clampedTop = Math.min(
                Math.max(startRect.top + dy, margin),
                bottomEdge - minH
              );
              top = clampedTop;
              height = bottomEdge - clampedTop;
            }

            applyFloatingGeometry(dialog, { left, top, width, height });
          };

          const finishResize = () => {
            window.removeEventListener("pointermove", onPointerMove);
            window.removeEventListener("pointerup", finishResize);
            window.removeEventListener("pointercancel", finishResize);
            dialog.classList.remove("is-window-resizing");
            if (document.body) {
              document.body.classList.remove("is-modal-window-interacting");
            }
            if (moved) {
              lastModalWindowInteractAt = Date.now();
            }
          };

          window.addEventListener("pointermove", onPointerMove);
          window.addEventListener("pointerup", finishResize);
          window.addEventListener("pointercancel", finishResize);
        });
        dialog.appendChild(handle);
      }
    }

    if (managedDialogs.length > 0) {
      // Prevent accidental backdrop dismiss right after releasing a drag/resize outside the modal
      if (typeof document.addEventListener === "function") {
        document.addEventListener(
          "click",
          (event) => {
            if (Date.now() - lastModalWindowInteractAt > 200) {
              return;
            }
            const t = event && event.target;
            if (
              t &&
              t.classList &&
              (t.classList.contains("project-modal-backdrop") ||
                t.classList.contains("boss-dialogue-modal-backdrop") ||
                t.classList.contains("board-lightbox-backdrop"))
            ) {
              if (typeof event.stopPropagation === "function") {
                event.stopPropagation();
              }
              if (typeof event.preventDefault === "function") {
                event.preventDefault();
              }
            }
          },
          true
        );
      }

      window.addEventListener("resize", () => {
        for (const dialog of managedDialogs) {
          clampFloatingDialogToViewport(dialog);
        }
      });
    }

    modalWindowsInitialized = true;
  }

  function bindEvents() {
    initDarkTooltipController();
    els.tabButtons.forEach((btn, idx) => {
      btn.addEventListener("click", () => {
        setActiveTab(btn.dataset.tab || "overview", { pushHistory: true });
      });

      btn.addEventListener("keydown", (event) => {
        const total = els.tabButtons.length;
        let nextIdx = null;
        if (event.key === "ArrowRight") {
          nextIdx = (idx + 1) % total;
        } else if (event.key === "ArrowLeft") {
          nextIdx = (idx - 1 + total) % total;
        } else if (event.key === "Home") {
          nextIdx = 0;
        } else if (event.key === "End") {
          nextIdx = total - 1;
        }
        if (nextIdx !== null) {
          event.preventDefault();
          const targetTab = els.tabButtons[nextIdx];
          setActiveTab(targetTab.dataset.tab || "overview", {
            focusTab: true,
            pushHistory: true,
          });
        }
      });
    });

    window.addEventListener("hashchange", () => {
      const route = parseHashRoute();
      if (route.ticketKey) {
        void navigateToTicketKey(route.ticketKey, { updateHash: true, pushHistory: false });
      } else {
        state.pendingDeepLinkTicketKey = null;
        setActiveTab(route.tab, { updateHash: false });
      }
    });

    if (els.bossTicketsPanel) {
      if (els.bossTicketsPanel.dataset) {
        els.bossTicketsPanel.dataset.mobileView = state.bossMobileView;
      }
      if (typeof els.bossTicketsPanel.setAttribute === "function") {
        els.bossTicketsPanel.setAttribute("data-mobile-view", state.bossMobileView);
      }
    }
    if (els.bossMobileBackBtn) {
      els.bossMobileBackBtn.addEventListener("click", () => {
        setNotice(els.bossDialogueError, null);
        setBossMobileView("list", { restoreScroll: true, focusReturn: true });
      });
    }
    if (els.bossDialogueModeChat) {
      els.bossDialogueModeChat.addEventListener("click", () => {
        setBossDialogueMode("chat");
      });
    }
    if (els.bossDialogueModeAll) {
      els.bossDialogueModeAll.addEventListener("click", () => {
        setBossDialogueMode("all");
      });
    }
    if (els.bossDialogueViewport) {
      els.bossDialogueViewport.addEventListener("scroll", () => {
        updateBossDialogueJumpLatest();
      });
    }
    if (els.bossDialogueJumpLatest) {
      els.bossDialogueJumpLatest.addEventListener("click", () => {
        const container = getBossDialogueScrollContainer();
        scrollBossDialogueToBottom(container, { smooth: true });
        els.bossDialogueJumpLatest.classList.add("hidden");
      });
    }
    if (els.bossDialogueExpandBtn) {
      els.bossDialogueExpandBtn.addEventListener("click", () => {
        openBossDialogueModal(els.bossDialogueExpandBtn);
      });
    }
    if (els.bossDialogueModalBackdrop) {
      els.bossDialogueModalBackdrop.addEventListener("click", (event) => {
        if (event && event.target === els.bossDialogueModalBackdrop) {
          closeBossDialogueModal({ restoreFocus: true });
        }
      });
    }
    if (els.bossDialogueModalClose) {
      els.bossDialogueModalClose.addEventListener("click", () => {
        closeBossDialogueModal({ restoreFocus: true });
      });
    }
    if (els.bossDialogueModalModeChat) {
      els.bossDialogueModalModeChat.addEventListener("click", () => {
        setBossDialogueMode("chat", { fromModal: true });
      });
    }
    if (els.bossDialogueModalModeAll) {
      els.bossDialogueModalModeAll.addEventListener("click", () => {
        setBossDialogueMode("all", { fromModal: true });
      });
    }
    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("popstate", (event) => {
        if (state.bossDialogueModalIgnoringPopstate) {
          state.bossDialogueModalIgnoringPopstate = false;
          return;
        }
        if (
          state.bossDialogueModalOpen &&
          !(event && event.state && event.state.__bossDialogueModal)
        ) {
          closeBossDialogueModal({ restoreFocus: true, fromPopstate: true });
        }
      });
      window.addEventListener("resize", () => {
        updateBossDialogueJumpLatest();
      });
    }
    if (els.bossAskReasoningBtn) {
      els.bossAskReasoningBtn.addEventListener("click", () => {
        if (els.bossDialogueRole) {
          els.bossDialogueRole.value = "boss";
        }
        const key = state.selectedBossTicketDetail
          ? state.selectedBossTicketDetail.ticket_key
          : "this ticket";
        els.bossDialogueInput.value = `Reasoning check for ${key}: What motivated this ticket, and what outcome do you expect?`;
        setBossComposerMode("write");
        els.bossDialogueInput.focus();
      });
    }
    if (els.bossDialogueModeWrite) {
      els.bossDialogueModeWrite.addEventListener("click", () => {
        setBossComposerMode("write");
        if (els.bossDialogueInput) {
          els.bossDialogueInput.focus();
        }
      });
    }
    if (els.bossDialogueModePreview) {
      els.bossDialogueModePreview.addEventListener("click", () => {
        setBossComposerMode("preview");
      });
    }
    if (els.bossStartCrewBtn) {
      els.bossStartCrewBtn.addEventListener("click", () => {
        void handleStartCrewClick();
      });
    }
    if (els.bossBumpTicketBtn) {
      els.bossBumpTicketBtn.addEventListener("click", () => {
        void handleBossBumpTicketClick();
      });
    }
    if (els.bossReopenTicketBtn) {
      els.bossReopenTicketBtn.addEventListener("click", () => {
        void handleReopenTicketClick();
      });
    }
    if (els.bossRerunDoneBtn) {
      els.bossRerunDoneBtn.addEventListener("click", () => {
        openBossRerunDoneConfirm();
      });
    }
    if (els.bossRerunDoneConfirmBtn) {
      els.bossRerunDoneConfirmBtn.addEventListener("click", () => {
        void handleStartCrewClick({ allowDone: true });
      });
    }
    if (els.bossRerunDoneCancelBtn) {
      els.bossRerunDoneCancelBtn.addEventListener("click", () => {
        closeBossRerunDoneConfirm({ restoreFocus: true });
      });
    }
    if (els.bossDialogueForm) {
      els.bossDialogueForm.addEventListener("submit", (event) => {
        void handleBossDialogueSubmit(event);
      });
    }
    if (els.bossAgentDetails) {
      els.bossAgentDetails.open = Boolean(state.bossAgentCoreExpanded);
      els.bossAgentDetails.addEventListener("toggle", () => {
        state.bossAgentCoreExpanded = els.bossAgentDetails.open;
      });
    }
    if (els.bossCrewLogDetails) {
      els.bossCrewLogDetails.addEventListener("toggle", () => {
        const expectedProgrammatic = els.bossCrewLogDetails.dataset.programmaticOpen;
        delete els.bossCrewLogDetails.dataset.programmaticOpen;
        if (expectedProgrammatic === String(els.bossCrewLogDetails.open)) {
          return;
        }
        const ticketIdKey =
          els.bossCrewLogDetails.dataset.ticketId ||
          (state.selectedBossTicketId !== null ? String(state.selectedBossTicketId) : "");
        if (ticketIdKey) {
          state.bossCrewLogExpanded[ticketIdKey] = els.bossCrewLogDetails.open;
        }
      });
    }

    for (const cluster of getAutopilotClusters()) {
      if (cluster.switchEl) {
        cluster.switchEl.addEventListener("change", () => {
          void handleAutopilotToggle(cluster.switchEl.checked);
        });
      }
      if (cluster.sweepBtn) {
        cluster.sweepBtn.addEventListener("click", () => {
          void handleAutopilotTrigger();
        });
      }
    }

    els.refreshBtn.addEventListener("click", () => {
      void refreshDashboard();
    });

    if (els.workloadsViewResources) {
      els.workloadsViewResources.addEventListener("click", () => {
        setWorkloadsViewMode("resources");
      });
    }
    if (els.workloadsViewCommands) {
      els.workloadsViewCommands.addEventListener("click", () => {
        setWorkloadsViewMode("commands");
      });
    }
    if (els.workloadsFreezeBtn) {
      els.workloadsFreezeBtn.addEventListener("click", () => {
        toggleWorkloadFreeze("overview");
      });
    }
    if (els.workloadsClearBtn) {
      els.workloadsClearBtn.addEventListener("click", () => {
        clearRecentWorkloads("overview");
      });
    }
    if (els.workloadsList) {
      els.workloadsList.addEventListener("scroll", () => {
        if (
          typeof els.workloadsList.scrollTop === "number" &&
          Number.isFinite(els.workloadsList.scrollTop) &&
          (isWorkloadScopeVisible("overview") || els.workloadsList.scrollTop > 0)
        ) {
          state.workloadScrollTop.overview = els.workloadsList.scrollTop;
        }
      });
    }

    if (els.projectOverviewBackdrop) {
      els.projectOverviewBackdrop.addEventListener("click", (event) => {
        if (event && event.target === els.projectOverviewBackdrop) {
          closeProjectOverviewModal({ restoreFocus: true });
        }
      });
    }
    if (els.projectModalClose) {
      els.projectModalClose.addEventListener("click", () => {
        closeProjectOverviewModal({ restoreFocus: true });
      });
    }
    if (els.archivedProjectsBtn) {
      els.archivedProjectsBtn.addEventListener("click", () => {
        void openArchivedProjectsModal();
      });
    }
    if (els.archivedProjectsClose) {
      els.archivedProjectsClose.addEventListener("click", () => {
        closeArchivedProjectsModal();
      });
    }
    if (els.archivedProjectsBackdrop) {
      els.archivedProjectsBackdrop.addEventListener("click", (event) => {
        if (event && event.target === els.archivedProjectsBackdrop) {
          closeArchivedProjectsModal();
        }
      });
    }
    if (els.metricsReportBtn) {
      els.metricsReportBtn.addEventListener("click", () => {
        openMetricsReportModal();
      });
    }
    if (els.metricsReportClose) {
      els.metricsReportClose.addEventListener("click", () => {
        closeMetricsReportModal();
      });
    }
    if (els.metricsReportBackdrop) {
      els.metricsReportBackdrop.addEventListener("click", (event) => {
        if (event && event.target === els.metricsReportBackdrop) {
          closeMetricsReportModal();
        }
      });
    }
    if (els.metricsReportCsvBtn) {
      els.metricsReportCsvBtn.addEventListener("click", () => {
        const win = state.metricsReportWindow || "24h";
        if (typeof window !== "undefined" && typeof window.open === "function") {
          window.open(`/api/metrics/report.csv?window=${encodeURIComponent(win)}`, "_blank", "noopener,noreferrer");
        }
      });
    }
    if (
      els.metricsReportWindowSwitch &&
      typeof els.metricsReportWindowSwitch.querySelectorAll === "function"
    ) {
      const rBtns = els.metricsReportWindowSwitch.querySelectorAll("[data-report-window]");
      for (const btn of rBtns) {
        btn.addEventListener("click", () => {
          const w = btn.getAttribute("data-report-window");
          if (w) void fetchMetricsReport(w);
        });
      }
    }
    state.metricsHistoryWindow = loadSavedMetricsWindow();
    syncMetricsWindowButtons(state.metricsHistoryWindow);
    if (els.metricsWindowSwitch && typeof els.metricsWindowSwitch.querySelectorAll === "function") {
      const winBtns = els.metricsWindowSwitch.querySelectorAll("[data-metrics-window]");
      for (const btn of winBtns) {
        btn.addEventListener("click", () => {
          const w = btn.getAttribute("data-metrics-window");
          if (!w) return;
          try {
            if (typeof window !== "undefined" && window.localStorage) {
              window.localStorage.setItem("nostromo_hq_metrics_window", w);
            }
          } catch {
            // Ignore storage errors
          }
          void fetchMetricsHistory(w);
        });
      }
      if (
        typeof window !== "undefined" &&
        window.location &&
        /^https?:$/i.test(String(window.location.protocol || ""))
      ) {
        void fetchMetricsHistory(state.metricsHistoryWindow);
      }
    }
    if (els.projectModalViewBoss) {
      els.projectModalViewBoss.addEventListener("click", () => {
        if (state.projectModalProject) {
          navigateToBossProjectFilter(state.projectModalProject, "");
        }
      });
    }

    initDraggableResizableModals();

    document.addEventListener("keydown", handleGlobalKeydown);

    if (els.liveRefreshToggle) {
      els.liveRefreshToggle.addEventListener("click", () => {
        toggleLiveRefresh();
      });
    }

    if (els.refreshInterval) {
      els.refreshInterval.addEventListener("change", () => {
        setRefreshIntervalSeconds(els.refreshInterval.value);
      });
    }

    const onFilterChange = () => {
      state.filters.project = els.filterProject.value;
      state.filters.role = els.filterRole.value;
      if (els.filterCrew) {
        state.filters.crew = els.filterCrew.value;
      }
      state.filters.status = els.filterStatus.value;
      void refreshTelemetryOnly();
    };

    els.filterProject.addEventListener("change", onFilterChange);
    els.filterRole.addEventListener("change", onFilterChange);
    if (els.filterCrew) {
      els.filterCrew.addEventListener("change", onFilterChange);
    }
    els.filterStatus.addEventListener("change", onFilterChange);

    els.filterResetBtn.addEventListener("click", () => {
      state.filters.project = "";
      state.filters.role = "";
      state.filters.crew = "";
      state.filters.status = "";
      state.overviewTelemetryExpanded = false;
      els.filterProject.value = "";
      els.filterRole.value = "";
      if (els.filterCrew) {
        els.filterCrew.value = "";
      }
      els.filterStatus.value = "";
      void refreshTelemetryOnly();
    });

    bindUberAgentEvents();
    bindDesignStudioEvents();
    bindThemeTextSizeAndLightboxEvents();
    if (typeof bindTimelineEvents === "function") {
      bindTimelineEvents();
    }
  }

  /* ========================================================================
     Pragmatic Theme Switcher (TKT-0066), Reading Size (TKT-0069),
     Screenshot Lightbox (TKT-0071), and Android Back Swipe (TKT-0079)
     ======================================================================== */
  const HQ_THEME_STORAGE_KEY = "nostromo-hq-theme";
  const HQ_TEXT_SIZE_STORAGE_KEY = "nostromo-hq-text-size";

  function readSavedHqTheme() {
    try {
      const saved = window.localStorage.getItem(HQ_THEME_STORAGE_KEY);
      if (saved === "light" || saved === "dark") {
        return saved;
      }
    } catch (_err) {
      // ignore storage errors
    }
    const attr =
      document.documentElement && typeof document.documentElement.getAttribute === "function"
        ? document.documentElement.getAttribute("data-theme")
        : null;
    return attr === "light" ? "light" : "dark";
  }

  function applyHqTheme(theme) {
    const normalized = theme === "light" ? "light" : "dark";
    state.theme = normalized;
    if (document.documentElement && typeof document.documentElement.setAttribute === "function") {
      document.documentElement.setAttribute("data-theme", normalized);
    }
    if (typeof document.querySelector === "function") {
      const cs = document.querySelector('meta[name="color-scheme"]');
      if (cs) {
        cs.setAttribute("content", normalized);
      }
      const tc = document.querySelector('meta[name="theme-color"]');
      if (tc) {
        tc.setAttribute("content", normalized === "light" ? "#f5f7fb" : "#0b1017");
      }
    }
    const isLight = normalized === "light";
    if (els.themeToggleBtn) {
      const label = isLight ? "Switch to dark theme" : "Switch to light theme";
      els.themeToggleBtn.setAttribute("aria-label", label);
      els.themeToggleBtn.setAttribute("aria-pressed", String(isLight));
      els.themeToggleBtn.setAttribute("data-tooltip", label);
    }
    if (els.themeIconSun) {
      els.themeIconSun.classList.toggle("hidden", isLight);
    }
    if (els.themeIconMoon) {
      els.themeIconMoon.classList.toggle("hidden", !isLight);
    }
  }

  function toggleHqTheme() {
    const next = state.theme === "light" ? "dark" : "light";
    applyHqTheme(next);
    try {
      window.localStorage.setItem(HQ_THEME_STORAGE_KEY, next);
    } catch (_err) {
      // ignore storage errors
    }
    hideDarkTooltip();
  }

  function readSavedHqTextSize() {
    try {
      const saved = window.localStorage.getItem(HQ_TEXT_SIZE_STORAGE_KEY);
      if (saved === "large") {
        return "large";
      }
    } catch (_err) {
      // ignore storage errors
    }
    return "normal";
  }

  function applyHqTextSize(size) {
    const normalized = size === "large" ? "large" : "normal";
    state.textSize = normalized;
    const isLarge = normalized === "large";
    if (document.documentElement) {
      if (isLarge && typeof document.documentElement.setAttribute === "function") {
        document.documentElement.setAttribute("data-text-size", "large");
      } else if (!isLarge && typeof document.documentElement.removeAttribute === "function") {
        document.documentElement.removeAttribute("data-text-size");
      }
    }
    const syncBtn = (btn) => {
      if (!btn) return;
      btn.textContent = isLarge ? "A−" : "A+";
      if (btn.classList) {
        btn.classList.toggle("is-active", isLarge);
      }
      if (typeof btn.setAttribute === "function") {
        btn.setAttribute("aria-pressed", String(isLarge));
        btn.setAttribute(
          "aria-label",
          isLarge ? "Use standard reading text size" : "Use larger reading text size"
        );
        btn.setAttribute(
          "data-tooltip",
          isLarge ? "Switch back to standard reading size" : "Enlarge reading text"
        );
      }
    };
    syncBtn(els.textSizeToggleBtn);
    if (typeof document.querySelectorAll === "function") {
      const toggles = document.querySelectorAll(".js-text-size-toggle");
      for (const btn of toggles) {
        syncBtn(btn);
      }
    }
  }

  function toggleHqTextSize() {
    const next = state.textSize === "large" ? "normal" : "large";
    applyHqTextSize(next);
    try {
      window.localStorage.setItem(HQ_TEXT_SIZE_STORAGE_KEY, next);
    } catch (_err) {
      // ignore storage errors
    }
    hideDarkTooltip();
  }

  function renderBoardScreenshotLightbox() {
    const lb = state.boardLightbox;
    if (!lb || !lb.open || !lb.items.length) {
      return;
    }
    const item = lb.items[lb.index];
    if (!item) {
      return;
    }
    if (els.boardLightboxTitle) {
      els.boardLightboxTitle.textContent = lb.project ? `${lb.project} · ${item.label}` : item.label;
    }
    if (els.boardLightboxCounter) {
      els.boardLightboxCounter.textContent = `${lb.index + 1} / ${lb.items.length}`;
    }
    if (els.boardLightboxImg) {
      els.boardLightboxImg.src = item.url;
      els.boardLightboxImg.alt = item.label;
    }
    if (els.boardLightboxOpenRaw) {
      els.boardLightboxOpenRaw.dataset.rawUrl = item.url;
    }
    const multi = lb.items.length > 1;
    if (els.boardLightboxPrev) {
      els.boardLightboxPrev.disabled = !multi;
    }
    if (els.boardLightboxNext) {
      els.boardLightboxNext.disabled = !multi;
    }
    if (els.boardLightboxStrip) {
      clearChildren(els.boardLightboxStrip);
      lb.items.forEach((thumbItem, idx) => {
        const thumbBtn = el(
          "button",
          `board-lightbox-thumb${idx === lb.index ? " is-active" : ""}`
        );
        thumbBtn.type = "button";
        thumbBtn.setAttribute("aria-label", `Show ${thumbItem.label}`);
        const thumbImg = el("img", "board-lightbox-thumb-img");
        thumbImg.src = thumbItem.url;
        thumbImg.alt = thumbItem.label;
        thumbImg.loading = "lazy";
        const thumbName = el("span", "board-lightbox-thumb-name mono", thumbItem.label);
        thumbBtn.appendChild(thumbImg);
        thumbBtn.appendChild(thumbName);
        thumbBtn.addEventListener("click", () => {
          lb.index = idx;
          renderBoardScreenshotLightbox();
        });
        els.boardLightboxStrip.appendChild(thumbBtn);
      });
    }
  }

  function openBoardScreenshotLightbox(projectName, items, index, triggerEl = null) {
    if (!els.boardLightbox || !Array.isArray(items) || items.length === 0) {
      return;
    }
    hideDarkTooltip();
    const validItems = items.filter((it) => it && it.url);
    if (validItems.length === 0) {
      return;
    }
    const safeIdx = Math.max(0, Math.min(Number(index) || 0, validItems.length - 1));
    state.boardLightbox.open = true;
    state.boardLightbox.project = String(projectName || "");
    state.boardLightbox.items = validItems;
    state.boardLightbox.index = safeIdx;
    state.boardLightbox.triggerEl = triggerEl || document.activeElement || null;

    if (
      !state.boardLightbox.historyPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.pushState === "function"
    ) {
      try {
        const prevState =
          window.history.state && typeof window.history.state === "object"
            ? window.history.state
            : {};
        window.history.pushState({ ...prevState, __hqScreenshotLightbox: true }, "");
        state.boardLightbox.historyPushed = true;
      } catch (_histErr) {
        state.boardLightbox.historyPushed = false;
      }
    }

    renderBoardScreenshotLightbox();
    els.boardLightbox.classList.remove("hidden");
    els.boardLightbox.setAttribute("aria-hidden", "false");
    if (els.boardLightboxClose && typeof els.boardLightboxClose.focus === "function") {
      els.boardLightboxClose.focus();
    }
  }

  function stepBoardScreenshotLightbox(delta) {
    const lb = state.boardLightbox;
    if (!lb || !lb.open || lb.items.length <= 1) {
      return;
    }
    lb.index = (lb.index + delta + lb.items.length) % lb.items.length;
    renderBoardScreenshotLightbox();
  }

  function closeBoardScreenshotLightbox({ restoreFocus = true, fromPopstate = false } = {}) {
    if (!state.boardLightbox || !state.boardLightbox.open) {
      return;
    }
    const prevTrigger = state.boardLightbox.triggerEl;
    state.boardLightbox.open = false;
    state.boardLightbox.triggerEl = null;

    if (els.boardLightbox) {
      els.boardLightbox.classList.add("hidden");
      els.boardLightbox.setAttribute("aria-hidden", "true");
    }

    if (state.boardLightbox.historyPushed) {
      state.boardLightbox.historyPushed = false;
      if (
        !fromPopstate &&
        typeof window !== "undefined" &&
        window.history &&
        window.history.state &&
        typeof window.history.state === "object" &&
        window.history.state.__hqScreenshotLightbox &&
        typeof window.history.back === "function"
      ) {
        state.ignoringOverlayPopstate = true;
        try {
          window.history.back();
        } catch (_backErr) {
          state.ignoringOverlayPopstate = false;
        }
      }
    }

    if (restoreFocus && prevTrigger && prevTrigger.isConnected !== false && typeof prevTrigger.focus === "function") {
      prevTrigger.focus();
    }
  }

  function buildTicketsBaseUrl() {
    const loc = typeof window !== "undefined" && window.location ? window.location : null;
    const proto = loc && loc.protocol === "https:" ? "https:" : "http:";
    const host = (loc && loc.hostname) || "localhost";
    return `${proto}//${host}:8081`;
  }

  function openTicketInTracker(ticketKey, options = {}) {
    const base = buildTicketsBaseUrl();
    const cleaned = typeof ticketKey === "string" ? ticketKey.trim() : "";
    const theme = state.theme === "light" ? "light" : "dark";
    const textSize = state.textSize === "large" ? "large" : "normal";
    const query = `?theme=${encodeURIComponent(theme)}&textSize=${encodeURIComponent(textSize)}`;
    const url = cleaned ? `${base}/${query}#${encodeURIComponent(cleaned)}` : `${base}/${query}`;
    const forceNewTab = Boolean(options && options.newTab);
    if (typeof window === "undefined") {
      return;
    }
    if (!forceNewTab && window.location && typeof window.location.assign === "function") {
      window.location.assign(url);
      return;
    }
    if (typeof window.open === "function") {
      window.open(url, "_blank", "noopener,noreferrer");
    }
  }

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

  function bindThemeTextSizeAndLightboxEvents() {
    applyHqTheme(readSavedHqTheme());
    applyHqTextSize(readSavedHqTextSize());

    if (els.ticketsNavBtn) {
      els.ticketsNavBtn.addEventListener("click", (event) => {
        const newTab = Boolean(event && (event.ctrlKey || event.metaKey || event.shiftKey));
        openTicketInTracker("", { newTab });
      });
    }
    if (els.bossOpenTicketsBtn) {
      els.bossOpenTicketsBtn.addEventListener("click", (event) => {
        const key = els.bossOpenTicketsBtn.dataset ? els.bossOpenTicketsBtn.dataset.ticketKey : "";
        const newTab = Boolean(event && (event.ctrlKey || event.metaKey || event.shiftKey));
        openTicketInTracker(key, { newTab });
      });
    }
    if (els.projectModalTabReadme) {
      els.projectModalTabReadme.addEventListener("click", () => {
        if (state.projectModalData) {
          renderProjectModalDocs(state.projectModalData, "readme");
        }
      });
    }
    if (els.projectModalTabChangelog) {
      els.projectModalTabChangelog.addEventListener("click", () => {
        if (state.projectModalData) {
          renderProjectModalDocs(state.projectModalData, "changelog");
        }
      });
    }

    if (els.themeToggleBtn) {
      els.themeToggleBtn.addEventListener("click", toggleHqTheme);
    }
    if (typeof document.querySelectorAll === "function") {
      const textToggles = document.querySelectorAll(".js-text-size-toggle");
      for (const btn of textToggles) {
        btn.addEventListener("click", toggleHqTextSize);
      }
    } else if (els.textSizeToggleBtn) {
      els.textSizeToggleBtn.addEventListener("click", toggleHqTextSize);
    }
    if (els.boardLightboxBackdrop) {
      els.boardLightboxBackdrop.addEventListener("click", () => {
        closeBoardScreenshotLightbox({ restoreFocus: true });
      });
    }
    if (els.boardLightboxClose) {
      els.boardLightboxClose.addEventListener("click", () => {
        closeBoardScreenshotLightbox({ restoreFocus: true });
      });
    }
    if (els.boardLightboxPrev) {
      els.boardLightboxPrev.addEventListener("click", () => stepBoardScreenshotLightbox(-1));
    }
    if (els.boardLightboxNext) {
      els.boardLightboxNext.addEventListener("click", () => stepBoardScreenshotLightbox(1));
    }
    if (els.boardLightboxOpenRaw) {
      els.boardLightboxOpenRaw.addEventListener("click", () => {
        const rawUrl = els.boardLightboxOpenRaw.dataset ? els.boardLightboxOpenRaw.dataset.rawUrl : "";
        if (rawUrl && typeof window !== "undefined" && typeof window.open === "function") {
          window.open(rawUrl, "_blank", "noopener,noreferrer");
        }
      });
    }

    // Unified SPA popstate handler for Android Back swipe across overlays, mobile detail, and tabs
    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("popstate", (event) => {
        if (state.ignoringOverlayPopstate) {
          state.ignoringOverlayPopstate = false;
          return;
        }
        const evState = event && event.state && typeof event.state === "object" ? event.state : {};
        if (state.boardLightbox && state.boardLightbox.open && !evState.__hqScreenshotLightbox) {
          closeBoardScreenshotLightbox({ restoreFocus: true, fromPopstate: true });
          return;
        }
        if (state.designStudio && state.designStudio.open && !evState.__hqDesignStudioModal) {
          closeDesignStudioModal({ restoreFocus: true, fromPopstate: true });
          return;
        }
        if (state.metricsReportModalOpen && !evState.__hqMetricsReportModal) {
          closeMetricsReportModal({ restoreFocus: true, fromPopstate: true });
          return;
        }
        if (state.archivedProjectsModalOpen && !evState.__hqArchivedProjectsModal) {
          closeArchivedProjectsModal({ restoreFocus: true, fromPopstate: true });
          return;
        }
        if (state.projectModalOpen && !evState.__hqProjectModal) {
          closeProjectOverviewModal({ restoreFocus: true, fromPopstate: true });
          return;
        }
        if (!(state.uberAgent && state.uberAgent.open)) {
          const route = parseHashRoute();
          if (
            state.bossMobileView === "detail" &&
            isMobileBossViewport() &&
            !evState.__hqBossMobileDetail
          ) {
            if (route.tab === "boss" && !route.ticketKey) {
              setBossMobileView("list", {
                restoreScroll: true,
                focusReturn: true,
                fromPopstate: true,
              });
              return;
            }
            if (route.tab !== "boss") {
              setBossMobileView("list", {
                restoreScroll: false,
                focusReturn: false,
                fromPopstate: true,
              });
            }
          }
          if (route.ticketKey) {
            void navigateToTicketKey(route.ticketKey, { updateHash: false, pushHistory: false });
          } else if (route.tab !== state.activeTab) {
            setActiveTab(route.tab, { updateHash: false });
          }
        }
      });
    }

    // Mobile in-content swipe-right on Boss ticket detail to return to ticket list
    if (els.bossDialogueDetail && typeof els.bossDialogueDetail.addEventListener === "function") {
      let sx = 0;
      let sy = 0;
      let ignoreSwipe = false;
      els.bossDialogueDetail.addEventListener(
        "touchstart",
        (ev) => {
          if (
            !isMobileBossViewport() ||
            state.bossMobileView !== "detail" ||
            !ev ||
            !ev.touches ||
            ev.touches.length !== 1
          ) {
            ignoreSwipe = true;
            return;
          }
          const t = ev.touches[0];
          sx = t.clientX;
          sy = t.clientY;
          ignoreSwipe = isInsideHorizontalUberScroller(ev.target);
        },
        { passive: true }
      );
      els.bossDialogueDetail.addEventListener(
        "touchend",
        (ev) => {
          if (ignoreSwipe || !ev || !ev.changedTouches || ev.changedTouches.length !== 1) {
            return;
          }
          const t = ev.changedTouches[0];
          const dx = t.clientX - sx;
          const dy = t.clientY - sy;
          if (dx >= 72 && Math.abs(dx) > Math.abs(dy) * 1.6) {
            setBossMobileView("list", { restoreScroll: true, focusReturn: true });
          }
        },
        { passive: true }
      );
    }
  }

  /* ========================================================================
     Uber Agent Collapsible Chat Sidebar (TKT-0081)
     ======================================================================== */

  const UBER_AGENT_MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
  const UBER_AGENT_POLL_MS = 1000;
  const UBER_AGENT_STARTER_PROMPTS = [
    "Summarize active crews",
    "Review blocked tickets",
    "Check host health",
  ];
  const UBER_TAB_LABELS = {
    overview: "Overview",
    boss: "Boss",
    "ui-designer": "UI-Designer",
    dev: "Dev",
    qa: "QA",
    "ui-grader": "UI-Grader",
  };

  function isMobileUberViewport() {
    return typeof window !== "undefined" && typeof window.innerWidth === "number"
      ? window.innerWidth <= 640
      : false;
  }

  function formatUberRelativeTime(isoString, nowMs = Date.now()) {
    const ts = parseStrictIsoTimestampMs(isoString);
    if (ts === null || !Number.isFinite(nowMs)) {
      return "";
    }
    const diffSec = Math.max(0, Math.floor((nowMs - ts) / 1000));
    if (diffSec < 45) {
      return "just now";
    }
    if (diffSec < 3600) {
      return `${Math.floor(diffSec / 60)}m ago`;
    }
    if (diffSec < 86400) {
      return `${Math.floor(diffSec / 3600)}h ago`;
    }
    return `${Math.floor(diffSec / 86400)}d ago`;
  }

  function formatUberElapsedSeconds(seconds) {
    if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds < 0) {
      return "0s";
    }
    const whole = Math.max(0, Math.round(seconds));
    if (whole < 60) {
      return `${whole}s`;
    }
    const mins = Math.floor(whole / 60);
    const rem = whole % 60;
    return rem > 0 ? `${mins}m ${rem}s` : `${mins}m`;
  }

  function computeUberLiveElapsedSeconds(startedAtIso, nowMs = Date.now()) {
    const startMs = parseStrictIsoTimestampMs(startedAtIso);
    if (startMs === null || !Number.isFinite(nowMs)) {
      return 0;
    }
    return Math.max(0, Math.floor((nowMs - startMs) / 1000));
  }

  function deriveUberChatTitle(messages) {
    if (!Array.isArray(messages)) {
      return "";
    }
    const firstUser = messages.find(
      (item) => item && item.role === "user" && typeof item.content === "string" && item.content.trim()
    );
    if (!firstUser) {
      return "";
    }
    const singleLine = firstUser.content.replace(/\s+/g, " ").trim();
    if (singleLine.length <= 44) {
      return singleLine;
    }
    return `${singleLine.slice(0, 43).trimEnd()}…`;
  }

  function getCurrentUberViewContext() {
    const tab = VALID_TABS.has(state.activeTab) ? state.activeTab : "overview";
    let ticketKey = null;
    let project = null;
    if (
      tab === "boss" &&
      state.selectedBossTicketDetail &&
      typeof state.selectedBossTicketDetail.ticket_key === "string" &&
      state.selectedBossTicketDetail.ticket_key.trim()
    ) {
      ticketKey = state.selectedBossTicketDetail.ticket_key.trim();
      if (
        typeof state.selectedBossTicketDetail.project === "string" &&
        state.selectedBossTicketDetail.project.trim()
      ) {
        project = state.selectedBossTicketDetail.project.trim();
      }
    } else if (state.projectModalOpen && state.projectModalProject) {
      project = String(state.projectModalProject).trim() || null;
    } else if (
      tab !== "overview" &&
      state.selectedArtifactProject &&
      typeof state.selectedArtifactProject[tab] === "string" &&
      state.selectedArtifactProject[tab].trim()
    ) {
      project = state.selectedArtifactProject[tab].trim();
    }
    return { tab, ticket_key: ticketKey, project };
  }

  function updateUberContextPill() {
    if (!els.uberAgentContextBtn || !els.uberAgentContextLabel) {
      return;
    }
    const ctx = getCurrentUberViewContext();
    const tabLabel = UBER_TAB_LABELS[ctx.tab] || "Overview";
    const summary = ctx.ticket_key
      ? ctx.ticket_key
      : ctx.project
        ? `${tabLabel} · ${ctx.project}`
        : tabLabel;
    const enabled = Boolean(state.uberAgent.contextEnabled);
    els.uberAgentContextBtn.classList.toggle("is-enabled", enabled);
    els.uberAgentContextBtn.setAttribute("aria-pressed", String(enabled));
    els.uberAgentContextLabel.textContent = enabled
      ? `Context · ${summary}`
      : "Context · Off";
    setCustomTooltip(
      els.uberAgentContextBtn,
      enabled
        ? `Including view context (${summary}) — click to exclude`
        : `View context excluded — click to include (${summary})`,
      enabled ? `View context enabled: ${summary}` : "View context disabled"
    );
  }

  function setUberAgentError(message) {
    state.uberAgent.error = message ? String(message) : null;
    if (!els.uberAgentError || !els.uberAgentErrorText) {
      return;
    }
    if (state.uberAgent.error) {
      els.uberAgentErrorText.textContent = state.uberAgent.error;
      els.uberAgentError.classList.remove("hidden");
    } else {
      els.uberAgentErrorText.textContent = "";
      els.uberAgentError.classList.add("hidden");
    }
  }

  function setUberResetConfirmOpen(isOpen, { restoreFocus = false } = {}) {
    state.uberAgent.resetConfirmOpen = Boolean(isOpen);
    if (els.uberAgentResetConfirm) {
      els.uberAgentResetConfirm.classList.toggle("hidden", !state.uberAgent.resetConfirmOpen);
    }
    if (!state.uberAgent.resetConfirmOpen && restoreFocus && els.uberAgentNewChatBtn) {
      els.uberAgentNewChatBtn.focus();
    }
  }

  function openUberLightbox(url, triggerEl = null) {
    if (!els.uberAgentLightbox || !els.uberAgentLightboxImg || !url) {
      return;
    }
    state.uberAgent.lightboxOpen = true;
    state.uberAgent.lightboxTriggerEl = triggerEl || document.activeElement || null;
    els.uberAgentLightboxImg.src = url;
    els.uberAgentLightbox.classList.remove("hidden");
    els.uberAgentLightbox.setAttribute("aria-hidden", "false");
    if (els.uberAgentLightboxClose && typeof els.uberAgentLightboxClose.focus === "function") {
      els.uberAgentLightboxClose.focus();
    }
  }

  function closeUberLightbox({ restoreFocus = true } = {}) {
    if (!state.uberAgent.lightboxOpen) {
      return;
    }
    state.uberAgent.lightboxOpen = false;
    if (els.uberAgentLightbox) {
      els.uberAgentLightbox.classList.add("hidden");
      els.uberAgentLightbox.setAttribute("aria-hidden", "true");
    }
    if (els.uberAgentLightboxImg) {
      els.uberAgentLightboxImg.removeAttribute("src");
    }
    const target = state.uberAgent.lightboxTriggerEl;
    state.uberAgent.lightboxTriggerEl = null;
    if (restoreFocus && target && typeof target.focus === "function") {
      target.focus();
    }
  }

  function updateUberTriggerDot() {
    if (!els.uberAgentTriggerDot) {
      return;
    }
    const isRunning =
      Boolean(state.uberAgent.stateData) && state.uberAgent.stateData.status === "running";
    const showDot = isRunning && !state.uberAgent.open;
    els.uberAgentTriggerDot.classList.toggle("hidden", !showDot);
  }

  function autoResizeUberInput() {
    const input = els.uberAgentInput;
    if (!input || !input.style) {
      return;
    }
    input.style.height = "auto";
    const scrollH = typeof input.scrollHeight === "number" ? input.scrollHeight : 0;
    if (scrollH > 0) {
      input.style.height = `${Math.min(140, Math.max(24, scrollH))}px`;
    }
  }

  function updateUberComposerControls() {
    const isRunning =
      Boolean(state.uberAgent.stateData) && state.uberAgent.stateData.status === "running";
    const hasDraft = Boolean(
      els.uberAgentInput &&
        typeof els.uberAgentInput.value === "string" &&
        els.uberAgentInput.value.trim()
    );
    const hasAttachments = state.uberAgent.pendingAttachments.length > 0;
    const isUploading = state.uberAgent.uploadingCount > 0;

    if (els.uberAgentNewChatBtn) {
      els.uberAgentNewChatBtn.disabled = isRunning || state.uberAgent.sending;
      setCustomTooltip(
        els.uberAgentNewChatBtn,
        isRunning ? "Stop active turn before starting a new chat" : "New chat",
        isRunning ? "New chat disabled while running" : "Start new chat"
      );
    }

    if (els.uberAgentAttachBtn) {
      els.uberAgentAttachBtn.disabled = isRunning || state.uberAgent.sending;
    }

    if (els.uberAgentSubmitBtn && els.uberAgentSubmitIcon) {
      if (isRunning) {
        els.uberAgentSubmitBtn.classList.add("is-stop");
        els.uberAgentSubmitBtn.type = "button";
        els.uberAgentSubmitBtn.disabled = state.uberAgent.stopping;
        els.uberAgentSubmitIcon.textContent = "■";
        setCustomTooltip(els.uberAgentSubmitBtn, "Stop generation", "Stop Uber Agent");
      } else {
        els.uberAgentSubmitBtn.classList.remove("is-stop");
        els.uberAgentSubmitBtn.type = "submit";
        els.uberAgentSubmitBtn.disabled =
          state.uberAgent.sending || isUploading || (!hasDraft && !hasAttachments);
        els.uberAgentSubmitIcon.textContent = "→";
        setCustomTooltip(els.uberAgentSubmitBtn, "Send (Enter)", "Send message");
      }
    }
  }

  function renderUberAttachmentsPreview() {
    const container = els.uberAgentAttachmentsPreview;
    if (!container) {
      return;
    }
    clearNode(container);
    const items = state.uberAgent.pendingAttachments;
    const uploading = state.uberAgent.uploadingCount > 0;
    if (items.length === 0 && !uploading) {
      container.classList.add("hidden");
      updateUberComposerControls();
      return;
    }
    container.classList.remove("hidden");

    for (const att of items) {
      const wrap = el("div", "uber-attachment-item");
      const thumbBtn = el("button", "uber-attachment-thumb-btn");
      thumbBtn.type = "button";
      setCustomTooltip(
        thumbBtn,
        att.original_name ? `Preview ${att.original_name}` : "Preview attached screenshot",
        "Preview attached screenshot"
      );
      const img = el("img", "uber-attachment-thumb");
      img.src = att.url;
      img.alt = att.original_name || "Attached screenshot";
      thumbBtn.appendChild(img);
      thumbBtn.addEventListener("click", () => {
        openUberLightbox(att.url, thumbBtn);
      });

      const removeBtn = el("button", "uber-attachment-remove", "×");
      removeBtn.type = "button";
      setCustomTooltip(removeBtn, "Remove attachment", "Remove attachment");
      removeBtn.addEventListener("click", () => {
        state.uberAgent.pendingAttachments = state.uberAgent.pendingAttachments.filter(
          (entry) => entry.filename !== att.filename
        );
        renderUberAttachmentsPreview();
      });

      wrap.appendChild(thumbBtn);
      wrap.appendChild(removeBtn);
      container.appendChild(wrap);
    }

    if (uploading) {
      container.appendChild(el("span", "uber-uploading-pill", "Uploading…"));
    }

    updateUberComposerControls();
  }

  function isUberThreadPinnedToBottom() {
    const thread = els.uberAgentThread;
    if (!thread) {
      return true;
    }
    const scrollHeight = typeof thread.scrollHeight === "number" ? thread.scrollHeight : 0;
    const clientHeight = typeof thread.clientHeight === "number" ? thread.clientHeight : 0;
    const scrollTop = typeof thread.scrollTop === "number" ? thread.scrollTop : 0;
    if (scrollHeight <= clientHeight + 8) {
      return true;
    }
    return scrollHeight - scrollTop - clientHeight <= 48;
  }

  function updateUberScrollBottomButton() {
    const thread = els.uberAgentThread;
    const btn = els.uberAgentScrollBottomBtn;
    if (!thread || !btn) {
      return;
    }
    const scrollHeight = typeof thread.scrollHeight === "number" ? thread.scrollHeight : 0;
    const clientHeight = typeof thread.clientHeight === "number" ? thread.clientHeight : 0;
    const isOverflowing = scrollHeight > clientHeight + 48;
    const pinned = isUberThreadPinnedToBottom();
    state.uberAgent.pinnedToBottom = pinned;
    btn.classList.toggle("hidden", !isOverflowing || pinned);
  }

  function scrollUberThreadToBottom({ smooth = false } = {}) {
    const thread = els.uberAgentThread;
    if (!thread) {
      return;
    }
    const targetTop = typeof thread.scrollHeight === "number" ? thread.scrollHeight : 0;
    if (smooth && typeof thread.scrollTo === "function") {
      thread.scrollTo({ top: targetTop, behavior: getScrollBehavior() });
    } else {
      thread.scrollTop = targetTop;
    }
    state.uberAgent.pinnedToBottom = true;
    updateUberScrollBottomButton();
  }

  function buildUberTraceBlock({ traceId, label, steps, isRunning, isExpanded, onToggle }) {
    const block = el("div", "uber-trace-block");
    const hasSteps = Array.isArray(steps) && steps.length > 0;
    const toggle = el(
      "button",
      hasSteps ? "uber-trace-toggle" : "uber-trace-toggle uber-trace-toggle-static"
    );
    toggle.type = "button";
    toggle.setAttribute("data-trace-id", traceId);
    if (hasSteps) {
      toggle.setAttribute("aria-expanded", String(Boolean(isExpanded)));
    } else {
      toggle.setAttribute("aria-expanded", "false");
    }

    if (isRunning) {
      const dot = el("span", "uber-trace-dot");
      dot.setAttribute("aria-hidden", "true");
      toggle.appendChild(dot);
    }

    toggle.appendChild(el("span", "uber-trace-label", label));

    const chevron = el("span", "uber-trace-chevron", "›");
    chevron.setAttribute("aria-hidden", "true");
    toggle.appendChild(chevron);

    const list = el("ul", isExpanded && hasSteps ? "uber-trace-steps" : "uber-trace-steps hidden");
    if (hasSteps) {
      for (const step of steps) {
        const text =
          step && typeof step.label === "string" && step.label.trim()
            ? step.label.trim()
            : step && typeof step.tool === "string"
              ? step.tool
              : "";
        if (text) {
          list.appendChild(el("li", "uber-trace-step-item", text));
        }
      }
    }
    if (hasSteps || isRunning) {
      toggle.addEventListener("click", () => {
        onToggle();
      });
    }

    block.appendChild(toggle);
    if (hasSteps || isRunning) {
      block.appendChild(list);
    }
    return block;
  }

  function createUberCopyIconSvg() {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("width", "13");
    svg.setAttribute("height", "13");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("fill", "none");
    svg.setAttribute("aria-hidden", "true");

    const rect1 = document.createElementNS(SVG_NS, "rect");
    rect1.setAttribute("x", "5.5");
    rect1.setAttribute("y", "5.5");
    rect1.setAttribute("width", "8");
    rect1.setAttribute("height", "8");
    rect1.setAttribute("rx", "1.5");
    rect1.setAttribute("stroke", "currentColor");
    rect1.setAttribute("stroke-width", "1.35");

    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", "M3.5 10.5H3A1.5 1.5 0 0 1 1.5 9V3A1.5 1.5 0 0 1 3 1.5h6A1.5 1.5 0 0 1 10.5 3v.5");
    path.setAttribute("stroke", "currentColor");
    path.setAttribute("stroke-width", "1.35");
    path.setAttribute("stroke-linecap", "round");

    svg.appendChild(rect1);
    svg.appendChild(path);
    return svg;
  }

  function copyUberReplyText(text, btn) {
    const raw = typeof text === "string" ? text : "";
    const markCopied = () => {
      if (!btn) {
        return;
      }
      btn.classList.add("is-copied");
      const labelNode = btn.querySelector(".uber-copy-label");
      if (labelNode) {
        labelNode.textContent = "Copied";
      }
      setTimeout(() => {
        btn.classList.remove("is-copied");
        if (labelNode) {
          labelNode.textContent = "Copy";
        }
      }, 1500);
    };

    if (
      typeof navigator !== "undefined" &&
      navigator.clipboard &&
      typeof navigator.clipboard.writeText === "function"
    ) {
      navigator.clipboard
        .writeText(raw)
        .then(markCopied)
        .catch(() => {});
    } else {
      markCopied();
    }
  }

  function buildUberMessageNode(msg) {
    if (msg.role === "user") {
      const turn = el("div", "uber-turn-user");
      turn.setAttribute("data-message-id", msg.id || "");
      if (Array.isArray(msg.attachments) && msg.attachments.length > 0) {
        const attRow = el("div", "uber-user-attachments");
        for (const att of msg.attachments) {
          if (!att || !att.url) {
            continue;
          }
          const wrap = el("div", "uber-user-thumb-item");
          const btn = el("button", "uber-attachment-thumb-btn");
          btn.type = "button";
          setCustomTooltip(
            btn,
            att.original_name ? `View ${att.original_name}` : "View attached screenshot",
            "View attached screenshot"
          );
          const img = el("img", "uber-attachment-thumb");
          img.src = att.url;
          img.alt = att.original_name || "Attached screenshot";
          btn.appendChild(img);
          btn.addEventListener("click", () => {
            openUberLightbox(att.url, btn);
          });
          wrap.appendChild(btn);
          attRow.appendChild(wrap);
        }
        turn.appendChild(attRow);
      }
      if (typeof msg.content === "string" && msg.content.trim()) {
        turn.appendChild(el("div", "uber-user-bubble", msg.content));
      }
      return turn;
    }

    const turn = el("article", "uber-turn-assistant");
    turn.setAttribute("data-message-id", msg.id || "");

    const steps = Array.isArray(msg.steps) ? msg.steps : [];
    const hasDuration = typeof msg.duration_seconds === "number" && Number.isFinite(msg.duration_seconds);
    if (hasDuration || steps.length > 0) {
      const durationLabel = hasDuration
        ? `Worked for ${formatUberElapsedSeconds(msg.duration_seconds)}`
        : `${steps.length} step${steps.length === 1 ? "" : "s"}`;
      const traceId = `msg-${msg.id || ""}`;
      const isExpanded = state.uberAgent.expandedStepIds.has(traceId);
      const traceBlock = buildUberTraceBlock({
        traceId,
        label: durationLabel,
        steps,
        isRunning: false,
        isExpanded,
        onToggle: () => {
          if (state.uberAgent.expandedStepIds.has(traceId)) {
            state.uberAgent.expandedStepIds.delete(traceId);
          } else {
            state.uberAgent.expandedStepIds.add(traceId);
          }
          state.uberAgent.completedSignature = "";
          if (state.uberAgent.stateData) {
            renderUberAgentState(state.uberAgent.stateData);
          }
        },
      });
      turn.appendChild(traceBlock);
    }

    if (typeof msg.content === "string" && msg.content.trim()) {
      const body = el("div", "uber-assistant-body md-prose");
      body.appendChild(renderMarkdownToFragment(msg.content, ""));
      if (typeof highlightDialogueTechnicalTokensInElement === "function") {
        const ctx = getCurrentUberViewContext();
        highlightDialogueTechnicalTokensInElement(body, "", { project: ctx.project || "" });
      }
      turn.appendChild(body);
    }

    const footer = el("div", "uber-assistant-footer");
    if (typeof msg.content === "string" && msg.content.trim()) {
      const copyBtn = el("button", "uber-copy-btn");
      copyBtn.type = "button";
      setCustomTooltip(copyBtn, "Copy reply", "Copy reply");
      copyBtn.appendChild(createUberCopyIconSvg());
      copyBtn.appendChild(el("span", "uber-copy-label", "Copy"));
      copyBtn.addEventListener("click", () => {
        copyUberReplyText(msg.content, copyBtn);
      });
      footer.appendChild(copyBtn);
    }

    const relTime = formatUberRelativeTime(msg.timestamp);
    if (relTime) {
      const timeEl = el("time", "uber-msg-time", relTime);
      if (msg.timestamp) {
        timeEl.setAttribute("datetime", msg.timestamp);
      }
      footer.appendChild(timeEl);
    }

    if (msg.interrupted) {
      footer.appendChild(el("span", "uber-msg-interrupted", "Interrupted"));
    }

    if (footer.childNodes.length > 0) {
      turn.appendChild(footer);
    }
    return turn;
  }

  function buildUberEmptyStateNode() {
    const empty = el("div", "uber-empty-state");
    empty.setAttribute("data-uber-empty", "true");
    empty.appendChild(el("p", "uber-empty-heading", "Ask Uber Agent anything about nostromo-hq"));
    empty.appendChild(
      el(
        "p",
        "uber-empty-sub",
        "Inspect crews, triage tickets, or paste screenshots directly into the composer."
      )
    );
    const chips = el("div", "uber-starter-chips");
    for (const promptText of UBER_AGENT_STARTER_PROMPTS) {
      const chip = el("button", "uber-starter-chip", promptText);
      chip.type = "button";
      chip.addEventListener("click", () => {
        if (els.uberAgentInput) {
          els.uberAgentInput.value = promptText;
          autoResizeUberInput();
          updateUberComposerControls();
          els.uberAgentInput.focus();
        }
        void handleUberAgentSend();
      });
      chips.appendChild(chip);
    }
    empty.appendChild(chips);
    return empty;
  }

  function renderUberLiveTurnInPlace(thread, data) {
    const existingLive =
      typeof thread.querySelector === "function"
        ? thread.querySelector("#uber-agent-live-turn")
        : null;

    if (!data || data.status !== "running") {
      if (existingLive && existingLive.parentNode === thread) {
        thread.removeChild(existingLive);
      }
      state.uberAgent.lastLiveSignature = "";
      state.uberAgent.lastLiveStepsSignature = "";
      state.uberAgent.lastLivePartial = null;
      return;
    }

    const elapsedSec = computeUberLiveElapsedSeconds(data.started_at);
    const ticker =
      typeof data.activity_ticker === "string" && data.activity_ticker.trim()
        ? data.activity_ticker.trim()
        : "Thinking…";
    const liveLabel = `Working… ${formatUberElapsedSeconds(elapsedSec)} · ${ticker}`;
    const activeSteps = Array.isArray(data.active_steps) ? data.active_steps : [];
    const partial = typeof data.partial_reply === "string" ? data.partial_reply : "";
    const hasSteps = activeSteps.length > 0;
    const isExpanded = Boolean(state.uberAgent.liveStepsExpanded && hasSteps);
    const stepsSig = JSON.stringify({
      steps: activeSteps.map((s) => (s && typeof s.label === "string" ? s.label : s && s.tool)),
      expanded: isExpanded,
    });

    let liveTurn = existingLive;
    let isNewLiveTurn = false;
    if (!liveTurn) {
      liveTurn = el("article", "uber-turn-assistant uber-turn-live");
      liveTurn.id = "uber-agent-live-turn";
      thread.appendChild(liveTurn);
      isNewLiveTurn = true;
      state.uberAgent.lastLiveStepsSignature = "";
      state.uberAgent.lastLivePartial = null;
    }

    let traceBlock =
      typeof liveTurn.querySelector === "function"
        ? liveTurn.querySelector(".uber-trace-block")
        : null;

    if (!traceBlock) {
      traceBlock = buildUberTraceBlock({
        traceId: "live-active",
        label: liveLabel,
        steps: activeSteps,
        isRunning: true,
        isExpanded,
        onToggle: () => {
          const curSteps =
            state.uberAgent.stateData && Array.isArray(state.uberAgent.stateData.active_steps)
              ? state.uberAgent.stateData.active_steps
              : [];
          if (curSteps.length === 0) {
            return;
          }
          state.uberAgent.liveStepsExpanded = !state.uberAgent.liveStepsExpanded;
          state.uberAgent.lastLiveStepsSignature = "";
          if (state.uberAgent.stateData) {
            renderUberLiveTurnInPlace(thread, state.uberAgent.stateData);
          }
        },
      });
      liveTurn.appendChild(traceBlock);
      state.uberAgent.lastLiveStepsSignature = stepsSig;
    } else {
      const labelNode =
        typeof traceBlock.querySelector === "function"
          ? traceBlock.querySelector(".uber-trace-label")
          : null;
      if (labelNode && labelNode.textContent !== liveLabel) {
        labelNode.textContent = liveLabel;
      }

      if (stepsSig !== state.uberAgent.lastLiveStepsSignature) {
        state.uberAgent.lastLiveStepsSignature = stepsSig;
        const toggleNode =
          typeof traceBlock.querySelector === "function"
            ? traceBlock.querySelector(".uber-trace-toggle")
            : null;
        if (toggleNode) {
          toggleNode.classList.toggle("uber-trace-toggle-static", !hasSteps);
          toggleNode.setAttribute("aria-expanded", String(isExpanded));
        }
        let stepsList =
          typeof traceBlock.querySelector === "function"
            ? traceBlock.querySelector(".uber-trace-steps")
            : null;
        if (!stepsList) {
          stepsList = el("ul", "uber-trace-steps hidden");
          traceBlock.appendChild(stepsList);
        }
        stepsList.classList.toggle("hidden", !isExpanded);
        clearNode(stepsList);
        for (const step of activeSteps) {
          const text =
            step && typeof step.label === "string" && step.label.trim()
              ? step.label.trim()
              : step && typeof step.tool === "string"
                ? step.tool
                : "";
          if (text) {
            stepsList.appendChild(el("li", "uber-trace-step-item", text));
          }
        }
      }
    }

    if (isNewLiveTurn || partial !== state.uberAgent.lastLivePartial) {
      state.uberAgent.lastLivePartial = partial;
      const existingBody =
        typeof liveTurn.querySelector === "function"
          ? liveTurn.querySelector(".uber-assistant-body")
          : null;
      if (partial.trim()) {
        const body = existingBody || el("div", "uber-assistant-body md-prose");
        clearNode(body);
        body.appendChild(renderMarkdownToFragment(partial, ""));
        if (typeof highlightDialogueTechnicalTokensInElement === "function") {
          const ctx = getCurrentUberViewContext();
          highlightDialogueTechnicalTokensInElement(body, "", { project: ctx.project || "" });
        }
        if (!existingBody) {
          liveTurn.appendChild(body);
        }
      } else if (existingBody && existingBody.parentNode === liveTurn) {
        liveTurn.removeChild(existingBody);
      }
    }
  }

  function renderUberAgentState(data) {
    state.uberAgent.stateData = data || {
      conversation_id: null,
      status: "idle",
      activity_ticker: null,
      started_at: null,
      partial_reply: "",
      active_steps: [],
      messages: [],
      error: null,
    };

    const current = state.uberAgent.stateData;
    const messages = Array.isArray(current.messages) ? current.messages : [];
    const isRunning = current.status === "running";

    updateUberTriggerDot();
    updateUberComposerControls();

    if (els.uberAgentChatTitle) {
      const titleText = deriveUberChatTitle(messages);
      els.uberAgentChatTitle.textContent = titleText;
      els.uberAgentChatTitle.classList.toggle("hidden", !titleText);
    }

    if (current.status === "error" && current.error) {
      setUberAgentError(current.error);
    } else if (isRunning) {
      setUberAgentError(null);
    }

    if (isRunning) {
      setUberResetConfirmOpen(false);
    }

    const thread = els.uberAgentThread;
    if (!thread) {
      return;
    }

    const wasPinned = state.uberAgent.pinnedToBottom || isUberThreadPinnedToBottom();
    const prevScrollTop = typeof thread.scrollTop === "number" ? thread.scrollTop : 0;

    const completedSig = JSON.stringify({
      empty: messages.length === 0 && !isRunning,
      messages: messages.map((m) => ({
        id: m.id,
        role: m.role,
        content: m.content,
        ts: m.timestamp,
        dur: m.duration_seconds,
        int: m.interrupted,
        steps: Array.isArray(m.steps) ? m.steps.length : 0,
        atts: Array.isArray(m.attachments) ? m.attachments.map((a) => a.filename) : [],
      })),
      expanded: Array.from(state.uberAgent.expandedStepIds).sort(),
    });

    if (completedSig !== state.uberAgent.completedSignature) {
      state.uberAgent.completedSignature = completedSig;
      state.uberAgent.lastLiveSignature = "";
      state.uberAgent.lastLiveStepsSignature = "";
      state.uberAgent.lastLivePartial = null;
      clearNode(thread);
      if (messages.length === 0 && !isRunning) {
        thread.appendChild(buildUberEmptyStateNode());
      } else {
        for (const msg of messages) {
          thread.appendChild(buildUberMessageNode(msg));
        }
      }
    }

    renderUberLiveTurnInPlace(thread, current);

    if (wasPinned) {
      scrollUberThreadToBottom({ smooth: false });
    } else {
      thread.scrollTop = prevScrollTop;
      updateUberScrollBottomButton();
    }

    syncUberPollingTimers();
  }

  function stopUberPollingTimers() {
    if (state.uberAgent.pollTimerId !== null) {
      clearInterval(state.uberAgent.pollTimerId);
      state.uberAgent.pollTimerId = null;
    }
    if (state.uberAgent.elapsedTimerId !== null) {
      clearInterval(state.uberAgent.elapsedTimerId);
      state.uberAgent.elapsedTimerId = null;
    }
  }

  function syncUberPollingTimers() {
    const isRunning =
      Boolean(state.uberAgent.stateData) && state.uberAgent.stateData.status === "running";
    if (!isRunning) {
      stopUberPollingTimers();
      return;
    }
    if (state.uberAgent.pollTimerId === null) {
      state.uberAgent.pollTimerId = setInterval(() => {
        void fetchUberAgentState({ silent: true });
      }, UBER_AGENT_POLL_MS);
    }
    if (state.uberAgent.elapsedTimerId === null) {
      state.uberAgent.elapsedTimerId = setInterval(() => {
        if (
          state.uberAgent.open &&
          els.uberAgentThread &&
          state.uberAgent.stateData &&
          state.uberAgent.stateData.status === "running"
        ) {
          renderUberLiveTurnInPlace(els.uberAgentThread, state.uberAgent.stateData);
        }
      }, 1000);
    }
  }

  async function fetchUberAgentState({ silent = false } = {}) {
    if (state.uberAgent.fetchInFlight) {
      return;
    }
    state.uberAgent.fetchInFlight = true;
    try {
      const response = await fetch("/api/uber-agent/state", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        if (!silent) {
          setUberAgentError(`Failed to sync Uber Agent state (HTTP ${response.status}).`);
        }
        return;
      }
      const data = await response.json();
      renderUberAgentState(data);
    } catch (err) {
      if (!silent) {
        const msg = err instanceof Error ? err.message : "Network error syncing Uber Agent.";
        setUberAgentError(msg);
      }
    } finally {
      state.uberAgent.fetchInFlight = false;
    }
  }

  function encodeUploadFilenameHeader(name) {
    const raw = String(name || "");
    if (!raw) {
      return "";
    }
    try {
      return encodeURIComponent(raw);
    } catch (_err) {
      return raw.replace(/[^\x20-\x7e]/g, "_");
    }
  }

  async function uploadUberAttachment(file) {
    if (!file) {
      return;
    }
    if (typeof file.size === "number" && file.size > UBER_AGENT_MAX_UPLOAD_BYTES) {
      setUberAgentError("Screenshot exceeds the 5 MiB size limit.");
      return;
    }
    state.uberAgent.uploadingCount += 1;
    renderUberAttachmentsPreview();
    setUberAgentError(null);
    try {
      const safeContentType =
        typeof file.type === "string"
          ? file.type.replace(/[^\x20-\x7e]/g, "").trim()
          : "";
      const headers = {
        Accept: "application/json",
        "Content-Type": safeContentType || "application/octet-stream",
      };
      if (file.name) {
        const encodedName = encodeUploadFilenameHeader(file.name);
        if (encodedName) {
          headers["X-Upload-Filename"] = encodedName;
        }
      }
      const response = await fetch("/api/uber-agent/upload", {
        method: "POST",
        headers,
        body: file,
      });
      let payload = null;
      try {
        payload = await response.json();
      } catch (_parseErr) {
        payload = null;
      }
      if (!response.ok) {
        const detail =
          payload && typeof payload.detail === "string"
            ? payload.detail
            : `Upload failed (HTTP ${response.status}).`;
        setUberAgentError(detail);
        return;
      }
      if (payload && payload.filename && payload.url) {
        state.uberAgent.pendingAttachments.push(payload);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to upload screenshot.";
      setUberAgentError(msg);
    } finally {
      state.uberAgent.uploadingCount = Math.max(0, state.uberAgent.uploadingCount - 1);
      renderUberAttachmentsPreview();
    }
  }

  async function handleUberAgentSend() {
    const isRunning =
      Boolean(state.uberAgent.stateData) && state.uberAgent.stateData.status === "running";
    if (isRunning) {
      await handleUberAgentStop();
      return;
    }
    if (state.uberAgent.sending || state.uberAgent.uploadingCount > 0) {
      return;
    }

    const messageText = els.uberAgentInput ? els.uberAgentInput.value.trim() : "";
    const attachmentFilenames = state.uberAgent.pendingAttachments.map((a) => a.filename);
    if (!messageText && attachmentFilenames.length === 0) {
      return;
    }

    state.uberAgent.sending = true;
    setUberAgentError(null);
    updateUberComposerControls();

    try {
      const body = {
        message: messageText,
        context: state.uberAgent.contextEnabled ? getCurrentUberViewContext() : null,
        attachments: attachmentFilenames,
      };
      const response = await fetch("/api/uber-agent/message", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify(body),
      });
      let payload = null;
      try {
        payload = await response.json();
      } catch (_parseErr) {
        payload = null;
      }
      if (!response.ok) {
        const detail =
          payload && typeof payload.detail === "string"
            ? payload.detail
            : `Failed to send message (HTTP ${response.status}).`;
        setUberAgentError(detail);
        return;
      }

      if (els.uberAgentInput) {
        els.uberAgentInput.value = "";
        autoResizeUberInput();
      }
      state.uberAgent.pendingAttachments = [];
      state.uberAgent.liveStepsExpanded = false;
      state.uberAgent.pinnedToBottom = true;
      renderUberAttachmentsPreview();
      if (payload) {
        renderUberAgentState(payload);
      }
      scrollUberThreadToBottom({ smooth: false });
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Network error sending message.";
      setUberAgentError(msg);
    } finally {
      state.uberAgent.sending = false;
      updateUberComposerControls();
    }
  }

  async function handleUberAgentStop() {
    if (state.uberAgent.stopping) {
      return;
    }
    state.uberAgent.stopping = true;
    updateUberComposerControls();
    try {
      const response = await fetch("/api/uber-agent/stop", {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      if (response.ok) {
        const data = await response.json();
        renderUberAgentState(data);
      } else {
        setUberAgentError(`Failed to stop turn (HTTP ${response.status}).`);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Network error stopping turn.";
      setUberAgentError(msg);
    } finally {
      state.uberAgent.stopping = false;
      updateUberComposerControls();
    }
  }

  async function handleUberAgentReset() {
    setUberAgentError(null);
    try {
      const response = await fetch("/api/uber-agent/reset", {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      let payload = null;
      try {
        payload = await response.json();
      } catch (_parseErr) {
        payload = null;
      }
      if (!response.ok) {
        const detail =
          payload && typeof payload.detail === "string"
            ? payload.detail
            : `Reset failed (HTTP ${response.status}).`;
        setUberAgentError(detail);
        return;
      }
      state.uberAgent.expandedStepIds.clear();
      state.uberAgent.liveStepsExpanded = false;
      state.uberAgent.completedSignature = "";
      state.uberAgent.lastLiveSignature = "";
      state.uberAgent.lastLiveStepsSignature = "";
      state.uberAgent.lastLivePartial = null;
      setUberResetConfirmOpen(false);
      if (payload) {
        renderUberAgentState(payload);
      }
      if (els.uberAgentInput && typeof els.uberAgentInput.focus === "function") {
        els.uberAgentInput.focus();
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Network error resetting chat.";
      setUberAgentError(msg);
    }
  }

  function openUberAgentDrawer({ focusInput = true } = {}) {
    if (!els.uberAgentDrawer || !els.uberAgentToggleBtn) {
      return;
    }
    if (state.uberAgent.open) {
      if (focusInput && els.uberAgentInput && typeof els.uberAgentInput.focus === "function") {
        els.uberAgentInput.focus();
      }
      return;
    }

    hideDarkTooltip();
    state.uberAgent.open = true;
    state.uberAgent.triggerEl = document.activeElement || els.uberAgentToggleBtn;
    state.uberAgent.savedScrollY = typeof window.scrollY === "number" ? window.scrollY : 0;
    state.uberAgent.openedHash =
      typeof window !== "undefined" && window.location ? String(window.location.hash || "") : "";
    state.uberAgent.openedTab = state.activeTab;
    state.uberAgent.navigatedWhileOpen = false;

    if (
      !state.uberAgent.historyPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.pushState === "function"
    ) {
      try {
        const prevState =
          window.history.state && typeof window.history.state === "object"
            ? window.history.state
            : {};
        window.history.pushState({ ...prevState, __uberAgentDrawer: true }, "");
        state.uberAgent.historyPushed = true;
      } catch (_histErr) {
        state.uberAgent.historyPushed = false;
      }
    }

    els.uberAgentDrawer.classList.remove("hidden");
    els.uberAgentDrawer.setAttribute("aria-hidden", "false");
    if (els.uberAgentDrawer.style) {
      els.uberAgentDrawer.style.transform = "";
    }
    els.uberAgentToggleBtn.classList.add("is-open");
    els.uberAgentToggleBtn.setAttribute("aria-expanded", "true");

    updateUberTriggerDot();
    updateUberContextPill();
    updateUberComposerControls();
    autoResizeUberInput();

    if (state.uberAgent.stateData) {
      renderUberAgentState(state.uberAgent.stateData);
    }
    void fetchUberAgentState({ silent: false });

    if (focusInput && els.uberAgentInput && typeof els.uberAgentInput.focus === "function") {
      els.uberAgentInput.focus();
    }
  }

  function closeUberAgentDrawer({
    restoreFocus = true,
    fromPopstate = false,
    preserveNavigation = false,
  } = {}) {
    if (!state.uberAgent.open) {
      return;
    }

    hideDarkTooltip();
    closeUberLightbox({ restoreFocus: false });
    setUberResetConfirmOpen(false);
    state.uberAgent.open = false;

    if (els.uberAgentDrawer) {
      els.uberAgentDrawer.classList.add("hidden");
      els.uberAgentDrawer.classList.remove("is-dragging");
      els.uberAgentDrawer.setAttribute("aria-hidden", "true");
      if (els.uberAgentDrawer.style) {
        els.uberAgentDrawer.style.transform = "";
      }
    }
    if (els.uberAgentToggleBtn) {
      els.uberAgentToggleBtn.classList.remove("is-open");
      els.uberAgentToggleBtn.setAttribute("aria-expanded", "false");
    }

    updateUberTriggerDot();

    const currentHash =
      typeof window !== "undefined" && window.location ? String(window.location.hash || "") : "";
    const didNavigateWhileOpen =
      state.uberAgent.navigatedWhileOpen ||
      currentHash !== state.uberAgent.openedHash ||
      state.activeTab !== state.uberAgent.openedTab;
    const shouldPreserveNavigation = Boolean(preserveNavigation || didNavigateWhileOpen);
    state.uberAgent.navigatedWhileOpen = false;

    const savedY = state.uberAgent.savedScrollY;
    if (
      !shouldPreserveNavigation &&
      typeof window !== "undefined" &&
      typeof window.scrollTo === "function"
    ) {
      window.scrollTo(0, savedY);
    }

    if (state.uberAgent.historyPushed) {
      state.uberAgent.historyPushed = false;
      if (!fromPopstate && typeof window !== "undefined" && window.history) {
        if (!shouldPreserveNavigation && typeof window.history.back === "function") {
          state.uberAgent.ignoringPopstate = true;
          try {
            window.history.back();
          } catch (_backErr) {
            state.uberAgent.ignoringPopstate = false;
          }
        } else if (
          typeof window.history.replaceState === "function" &&
          window.history.state &&
          typeof window.history.state === "object" &&
          window.history.state.__uberAgentDrawer
        ) {
          const cleaned = { ...window.history.state };
          delete cleaned.__uberAgentDrawer;
          try {
            window.history.replaceState(Object.keys(cleaned).length > 0 ? cleaned : null, "");
          } catch (_replaceErr) {
            // ignore history replace errors
          }
        }
      }
    }

    if (restoreFocus && els.uberAgentToggleBtn && typeof els.uberAgentToggleBtn.focus === "function") {
      els.uberAgentToggleBtn.focus();
    }
  }

  function toggleUberAgentDrawer() {
    if (state.uberAgent.open) {
      closeUberAgentDrawer({ restoreFocus: true });
    } else {
      openUberAgentDrawer({ focusInput: true });
    }
  }

  function isInsideHorizontalUberScroller(targetNode) {
    let cursor =
      targetNode && targetNode.nodeType === 1
        ? targetNode
        : targetNode && (targetNode.parentElement || targetNode.parentNode);
    while (cursor && cursor !== els.uberAgentDrawer && cursor.nodeType === 1) {
      const tag = typeof cursor.tagName === "string" ? cursor.tagName.toUpperCase() : "";
      const isScrollCandidate =
        tag === "PRE" ||
        tag === "CODE" ||
        tag === "TABLE" ||
        (cursor.classList &&
          (cursor.classList.contains("md-table-wrap") ||
            cursor.classList.contains("table-scroll") ||
            cursor.classList.contains("timeline-scroller") ||
            cursor.classList.contains("uber-attachments-preview")));
      if (
        isScrollCandidate &&
        typeof cursor.scrollWidth === "number" &&
        typeof cursor.clientWidth === "number" &&
        cursor.scrollWidth > cursor.clientWidth + 1
      ) {
        return true;
      }
      cursor = cursor.parentElement;
    }
    return false;
  }

  function bindUberAgentEvents() {
    if (!els.uberAgentDrawer || !els.uberAgentToggleBtn) {
      return;
    }

    els.uberAgentToggleBtn.addEventListener("click", () => {
      toggleUberAgentDrawer();
    });

    if (els.uberAgentCloseBtn) {
      els.uberAgentCloseBtn.addEventListener("click", () => {
        closeUberAgentDrawer({ restoreFocus: true });
      });
    }

    if (els.uberAgentNewChatBtn) {
      els.uberAgentNewChatBtn.addEventListener("click", () => {
        const messages =
          state.uberAgent.stateData && Array.isArray(state.uberAgent.stateData.messages)
            ? state.uberAgent.stateData.messages
            : [];
        if (messages.length === 0) {
          void handleUberAgentReset();
        } else {
          setUberResetConfirmOpen(!state.uberAgent.resetConfirmOpen);
        }
      });
    }

    if (els.uberAgentResetConfirmBtn) {
      els.uberAgentResetConfirmBtn.addEventListener("click", () => {
        void handleUberAgentReset();
      });
    }

    if (els.uberAgentResetCancelBtn) {
      els.uberAgentResetCancelBtn.addEventListener("click", () => {
        setUberResetConfirmOpen(false, { restoreFocus: true });
      });
    }

    if (els.uberAgentErrorDismiss) {
      els.uberAgentErrorDismiss.addEventListener("click", () => {
        setUberAgentError(null);
      });
    }

    if (els.uberAgentContextBtn) {
      els.uberAgentContextBtn.addEventListener("click", () => {
        state.uberAgent.contextEnabled = !state.uberAgent.contextEnabled;
        updateUberContextPill();
      });
    }

    if (els.uberAgentAttachBtn && els.uberAgentFileInput) {
      els.uberAgentAttachBtn.addEventListener("click", () => {
        els.uberAgentFileInput.value = "";
        els.uberAgentFileInput.click();
      });
      els.uberAgentFileInput.addEventListener("change", () => {
        const files = els.uberAgentFileInput.files ? Array.from(els.uberAgentFileInput.files) : [];
        for (const file of files) {
          void uploadUberAttachment(file);
        }
      });
    }

    if (els.uberAgentInput) {
      els.uberAgentInput.addEventListener("input", () => {
        autoResizeUberInput();
        updateUberComposerControls();
      });
      els.uberAgentInput.addEventListener("keydown", (event) => {
        if (
          event &&
          event.key === "Enter" &&
          !event.shiftKey &&
          !event.isComposing &&
          event.keyCode !== 229
        ) {
          event.preventDefault();
          void handleUberAgentSend();
        }
      });
      els.uberAgentInput.addEventListener("paste", (event) => {
        const items =
          event && event.clipboardData && event.clipboardData.items
            ? Array.from(event.clipboardData.items)
            : [];
        const imageItems = items.filter(
          (item) => item && typeof item.type === "string" && item.type.startsWith("image/")
        );
        if (imageItems.length === 0) {
          return;
        }
        event.preventDefault();
        for (const item of imageItems) {
          const file = typeof item.getAsFile === "function" ? item.getAsFile() : null;
          if (file) {
            void uploadUberAttachment(file);
          }
        }
      });
    }

    if (els.uberAgentComposerForm) {
      els.uberAgentComposerForm.addEventListener("submit", (event) => {
        if (event && typeof event.preventDefault === "function") {
          event.preventDefault();
        }
        void handleUberAgentSend();
      });
    }

    if (els.uberAgentSubmitBtn) {
      els.uberAgentSubmitBtn.addEventListener("click", (event) => {
        const isRunning =
          Boolean(state.uberAgent.stateData) && state.uberAgent.stateData.status === "running";
        if (isRunning) {
          if (event && typeof event.preventDefault === "function") {
            event.preventDefault();
          }
          void handleUberAgentStop();
        }
      });
    }

    if (els.uberAgentThread) {
      els.uberAgentThread.addEventListener("scroll", () => {
        updateUberScrollBottomButton();
      });
    }

    if (els.uberAgentScrollBottomBtn) {
      els.uberAgentScrollBottomBtn.addEventListener("click", () => {
        scrollUberThreadToBottom({ smooth: true });
      });
    }

    if (els.uberAgentLightbox) {
      els.uberAgentLightbox.addEventListener("click", (event) => {
        if (event && event.target === els.uberAgentLightbox) {
          closeUberLightbox({ restoreFocus: true });
        }
      });
    }
    if (els.uberAgentLightboxClose) {
      els.uberAgentLightboxClose.addEventListener("click", () => {
        closeUberLightbox({ restoreFocus: true });
      });
    }

    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("popstate", (event) => {
        if (state.uberAgent.ignoringPopstate) {
          state.uberAgent.ignoringPopstate = false;
          return;
        }
        if (state.uberAgent.open && !(event && event.state && event.state.__uberAgentDrawer)) {
          closeUberAgentDrawer({ restoreFocus: true, fromPopstate: true });
        }
      });
    }

    // Natural mobile swipe-right dismiss (ignoring horizontal code/table scrollers)
    let swipeStartX = 0;
    let swipeStartY = 0;
    let swipeLastDx = 0;
    let swipeLastDy = 0;
    let swipeIgnored = false;
    let swipeDragging = false;

    els.uberAgentDrawer.addEventListener(
      "touchstart",
      (event) => {
        if (!state.uberAgent.open || !event || !event.touches || event.touches.length !== 1) {
          swipeIgnored = true;
          return;
        }
        const touch = event.touches[0];
        swipeStartX = touch.clientX;
        swipeStartY = touch.clientY;
        swipeLastDx = 0;
        swipeLastDy = 0;
        swipeDragging = false;
        swipeIgnored = isInsideHorizontalUberScroller(event.target);
      },
      { passive: true }
    );

    els.uberAgentDrawer.addEventListener(
      "touchmove",
      (event) => {
        if (swipeIgnored || !state.uberAgent.open || !event || !event.touches || event.touches.length !== 1) {
          return;
        }
        const touch = event.touches[0];
        const dx = touch.clientX - swipeStartX;
        const dy = touch.clientY - swipeStartY;
        swipeLastDx = dx;
        swipeLastDy = dy;
        if (!swipeDragging) {
          if (dx > 12 && Math.abs(dx) > Math.abs(dy) * 1.6) {
            swipeDragging = true;
            els.uberAgentDrawer.classList.add("is-dragging");
          } else if (Math.abs(dy) > 16) {
            swipeIgnored = true;
            return;
          }
        }
        if (swipeDragging && els.uberAgentDrawer.style) {
          els.uberAgentDrawer.style.transform = `translateX(${Math.max(0, dx)}px)`;
        }
      },
      { passive: true }
    );

    const finishSwipe = () => {
      if (!swipeDragging) {
        swipeIgnored = false;
        return;
      }
      const shouldDismiss =
        swipeLastDx >= 72 && Math.abs(swipeLastDx) > Math.abs(swipeLastDy) * 1.6;
      swipeDragging = false;
      swipeIgnored = false;
      els.uberAgentDrawer.classList.remove("is-dragging");
      if (els.uberAgentDrawer.style) {
        els.uberAgentDrawer.style.transform = "";
      }
      if (shouldDismiss) {
        closeUberAgentDrawer({ restoreFocus: true });
      }
    };

    els.uberAgentDrawer.addEventListener("touchend", finishSwipe, { passive: true });
    els.uberAgentDrawer.addEventListener("touchcancel", () => {
      swipeDragging = false;
      swipeIgnored = false;
      els.uberAgentDrawer.classList.remove("is-dragging");
      if (els.uberAgentDrawer.style) {
        els.uberAgentDrawer.style.transform = "";
      }
    });

    updateUberContextPill();
    updateUberComposerControls();
  }

  /* ========================================================================
     Compact ManicTime-Style Overview Activity Timeline (TKT-0072)
     ======================================================================== */

  const TIMELINE_MIN_ZOOM = 1;
  const TIMELINE_MAX_ZOOM = 24;
  const TIMELINE_ZOOM_STEP = 1.5;
  const TIMELINE_LABEL_MIN_WIDTH_PX = 58;
  const TIMELINE_BAR_MIN_WIDTH_PX = 4;
  const TIMELINE_RAIL_WIDTH_DESKTOP = 76;
  const TIMELINE_RAIL_WIDTH_MOBILE = 64;
  const TIMELINE_MONTH_NAMES = [
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
  ];
  const TIMELINE_ROLE_LABELS = {
    boss: "Boss",
    "ui-designer": "Design",
    dev: "Dev",
    qa: "QA",
    "ui-grader": "UI-Grader",
    "security-auditor": "Security Audit",
    "design-checkup": "Design Checkup",
  };

  function getTimelineRailWidthPx() {
    if (typeof window !== "undefined" && typeof window.innerWidth === "number" && window.innerWidth <= 720) {
      return TIMELINE_RAIL_WIDTH_MOBILE;
    }
    return TIMELINE_RAIL_WIDTH_DESKTOP;
  }

  function formatTimelineDuration(seconds) {
    if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds < 0) {
      return "0m";
    }
    const whole = Math.round(seconds);
    if (whole < 60) {
      return `${whole}s`;
    }
    const totalMinutes = Math.floor(whole / 60);
    if (totalMinutes < 60) {
      return `${totalMinutes}m`;
    }
    const hours = Math.floor(totalMinutes / 60);
    const remMins = totalMinutes % 60;
    if (hours < 24) {
      return remMins > 0 ? `${hours}h ${remMins}m` : `${hours}h`;
    }
    const days = Math.floor(hours / 24);
    const remHours = hours % 24;
    return remHours > 0 ? `${days}d ${remHours}h` : `${days}d`;
  }

  function formatTimelineBytes(bytes) {
    if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes < 0) {
      return "0 B";
    }
    if (bytes < 1024) {
      return `${Math.round(bytes)} B`;
    }
    const kib = bytes / 1024;
    if (kib < 1024) {
      return `${kib >= 100 ? Math.round(kib) : kib.toFixed(1)} KiB`;
    }
    const mib = kib / 1024;
    if (mib < 1024) {
      return `${mib >= 100 ? Math.round(mib) : mib.toFixed(1)} MiB`;
    }
    const gib = mib / 1024;
    return `${gib >= 100 ? Math.round(gib) : gib.toFixed(2)} GiB`;
  }

  function formatTimelineTokens(count) {
    if (typeof count !== "number" || !Number.isFinite(count) || count <= 0) {
      return "0";
    }
    if (count >= 1000000) {
      return `${(count / 1000000).toFixed(1)}M`;
    }
    if (count >= 1000) {
      return `${(count / 1000).toFixed(1)}k`;
    }
    return String(Math.round(count));
  }

  function formatTimelineClock(ms, includeDate = false) {
    const dt = new Date(ms);
    if (Number.isNaN(dt.getTime())) {
      return "—";
    }
    const hh = String(dt.getHours()).padStart(2, "0");
    const mm = String(dt.getMinutes()).padStart(2, "0");
    if (!includeDate) {
      return `${hh}:${mm}`;
    }
    const mon = TIMELINE_MONTH_NAMES[dt.getMonth()] || "";
    return `${mon} ${dt.getDate()} ${hh}:${mm}`;
  }

  function formatTimelineTickLabel(ms, stepMs, spanMs) {
    const dt = new Date(ms);
    if (Number.isNaN(dt.getTime())) {
      return "";
    }
    const mon = TIMELINE_MONTH_NAMES[dt.getMonth()] || "";
    const hh = String(dt.getHours()).padStart(2, "0");
    const mm = String(dt.getMinutes()).padStart(2, "0");
    if (spanMs > 36 * 3600 * 1000 && stepMs >= 12 * 3600 * 1000) {
      return `${mon} ${dt.getDate()}`;
    }
    if (spanMs > 36 * 3600 * 1000 && dt.getHours() === 0 && dt.getMinutes() === 0) {
      return `${mon} ${dt.getDate()}`;
    }
    return `${hh}:${mm}`;
  }

  function resolveTimelineRoleClass(role) {
    const normalized = String(role || "").trim().toLowerCase();
    if (normalized === "boss") {
      return "tl-role-boss";
    }
    if (normalized === "ui-designer" || normalized === "design" || normalized === "security-auditor" || normalized === "design-checkup") {
      return "tl-role-design";
    }
    if (normalized === "qa") {
      return "tl-role-qa";
    }
    if (normalized === "ui-grader" || normalized === "grader") {
      return "tl-role-grader";
    }
    return "tl-role-dev";
  }

  function formatTimelineRoleLabel(role) {
    const normalized = String(role || "").trim().toLowerCase();
    return TIMELINE_ROLE_LABELS[normalized] || (normalized ? normalized.toUpperCase() : "Dev");
  }

  function chooseTimelineTickStepMs(spanMs, trackWidthPx) {
    const targetTicks = Math.max(3, Math.floor(trackWidthPx / 110));
    const rawStepMs = spanMs / targetTicks;
    const candidates = [
      5 * 60 * 1000,
      10 * 60 * 1000,
      15 * 60 * 1000,
      30 * 60 * 1000,
      60 * 60 * 1000,
      2 * 60 * 60 * 1000,
      3 * 60 * 60 * 1000,
      6 * 60 * 60 * 1000,
      12 * 60 * 60 * 1000,
      24 * 60 * 60 * 1000,
      48 * 60 * 60 * 1000,
    ];
    for (const step of candidates) {
      if (step >= rawStepMs) {
        return step;
      }
    }
    return candidates[candidates.length - 1];
  }

  function computeTimelineTrackWidthPx() {
    const railW = getTimelineRailWidthPx();
    const scrollerWidth =
      els.timelineScroller &&
      typeof els.timelineScroller.clientWidth === "number" &&
      els.timelineScroller.clientWidth > 0
        ? els.timelineScroller.clientWidth
        : 1200;
    const baseTrackWidth = Math.max(240, scrollerWidth - railW);
    return Math.max(baseTrackWidth, Math.round(baseTrackWidth * state.timeline.zoom));
  }

  function getTimelineMaxScrollLeft() {
    if (!els.timelineScroller) {
      return 0;
    }
    const clientW = els.timelineScroller.clientWidth || 0;
    const computedW = getTimelineRailWidthPx() + computeTimelineTrackWidthPx();
    const scrollW = Math.max(els.timelineScroller.scrollWidth || 0, computedW);
    return Math.max(0, scrollW - clientW);
  }

  function updateTimelineNowButtonState() {
    if (!els.timelineSnapNow || !els.timelineScroller) {
      return;
    }
    const maxScroll = getTimelineMaxScrollLeft();
    const inHistory = maxScroll > 4 && !state.timeline.pinnedToLive;
    els.timelineSnapNow.classList.toggle("is-history-mode", inHistory);
  }

  function syncTimelineRangeButtons() {
    if (!Array.isArray(els.timelineRangeButtons)) {
      return;
    }
    els.timelineRangeButtons.forEach((btn) => {
      if (!btn || !btn.dataset) {
        return;
      }
      const btnHours = Number(btn.dataset.timelineHours);
      const isActive = btnHours === state.timeline.rangeHours;
      btn.classList.toggle("is-active", isActive);
      btn.setAttribute("aria-pressed", isActive ? "true" : "false");
    });
  }

  function renderTimelineSummaryStrip(summary) {
    if (!summary) {
      return;
    }
    if (els.timelineMetricUtil) {
      const activeText = formatTimelineDuration(summary.active_seconds);
      const idleText = formatTimelineDuration(summary.idle_seconds);
      els.timelineMetricUtil.textContent = `Active ${activeText} · Idle ${idleText}`;
      const utilPct =
        typeof summary.utilization_pct === "number" ? summary.utilization_pct.toFixed(1) : "0.0";
      const gaps = typeof summary.idle_gaps_count === "number" ? summary.idle_gaps_count : 0;
      const utilTip = `Utilization ${utilPct}% · ${gaps} idle gap${gaps === 1 ? "" : "s"}`;
      els.timelineMetricUtil.setAttribute("data-tooltip-compact", "true");
      setCustomTooltip(els.timelineMetricUtil, utilTip, utilTip);
    }

    if (els.timelineMetricCompute) {
      const cloudSec = typeof summary.cloud_seconds === "number" ? summary.cloud_seconds : 0;
      const localSec = typeof summary.local_seconds === "number" ? summary.local_seconds : 0;
      if (cloudSec + localSec > 0) {
        const cloudPct = Math.max(0, Math.min(100, Math.round(summary.cloud_pct || 0)));
        const localPct = Math.max(0, 100 - cloudPct);
        els.timelineMetricCompute.textContent = `Cloud ${cloudPct}% · Local ${localPct}%`;
        const inTok = formatTimelineTokens(summary.total_input_tokens);
        const outTok = formatTimelineTokens(summary.total_output_tokens);
        const computeTip =
          `Cloud AI ${formatTimelineDuration(cloudSec)} · Local ${formatTimelineDuration(localSec)}\n` +
          `Tokens: ${inTok} in · ${outTok} out`;
        els.timelineMetricCompute.setAttribute("data-tooltip-compact", "true");
        setCustomTooltip(els.timelineMetricCompute, computeTip, computeTip);
      } else {
        els.timelineMetricCompute.textContent = "Cloud — · Local —";
        els.timelineMetricCompute.setAttribute("data-tooltip-compact", "true");
        setCustomTooltip(els.timelineMetricCompute, "No transcript activity in this window");
      }
    }

    if (els.timelineMetricNet) {
      const rxText = formatTimelineBytes(summary.net_rx_bytes);
      const txText = formatTimelineBytes(summary.net_tx_bytes);
      els.timelineMetricNet.textContent = `Net ↓ ${rxText} · ↑ ${txText}`;
      const netTip = `Non-loopback network transfer in window\nRX ${rxText} · TX ${txText}`;
      els.timelineMetricNet.setAttribute("data-tooltip-compact", "true");
      setCustomTooltip(els.timelineMetricNet, netTip, netTip);
    }
  }

  function renderActivityTimeline(payload, options = {}) {
    if (!payload || !els.timelineScroller || !els.timelineAxisTrack || !els.timelineLanesBody) {
      return;
    }

    const preserveScroll = options.preserveScroll !== false;
    const scroller = els.timelineScroller;

    renderTimelineSummaryStrip(payload.summary);

    const overviewPanel = els.tabPanels && els.tabPanels.overview;
    const overviewPanelHidden = Boolean(
      overviewPanel &&
        (overviewPanel.hidden ||
          (overviewPanel.classList && overviewPanel.classList.contains("hidden")))
    );
    const scrollerClientWidth =
      typeof scroller.clientWidth === "number" && Number.isFinite(scroller.clientWidth)
        ? scroller.clientWidth
        : 0;
    if (scrollerClientWidth <= 0 || overviewPanelHidden) {
      // Defer layout/scroll updates while Overview is hidden so display:none (scrollLeft=0, clientWidth=0)
      // never wipes saved history scrollLeft or writes a 1200px fallback track width on narrow viewports.
      state.timeline.needsRender = true;
      return;
    }

    state.timeline.needsRender = false;
    state.timeline.lastRenderedClientWidth = scrollerClientWidth;

    const prevScrollLeft =
      typeof scroller.scrollLeft === "number" && Number.isFinite(scroller.scrollLeft)
        ? scroller.scrollLeft
        : state.timeline.savedScrollLeft;

    const winStartMs = Date.parse(payload.window_start);
    const winEndMs = Date.parse(payload.window_end);
    const nowMs = Date.parse(payload.now);
    if (!Number.isFinite(winStartMs) || !Number.isFinite(winEndMs) || winEndMs <= winStartMs) {
      return;
    }

    const spanMs = winEndMs - winStartMs;
    const railW = getTimelineRailWidthPx();
    const trackWidthPx = computeTimelineTrackWidthPx();
    const totalCanvasWidthPx = railW + trackWidthPx;
    const pxPerMs = trackWidthPx / spanMs;
    const includeDateInTip = spanMs > 36 * 3600 * 1000;

    if (els.timelineCanvas && els.timelineCanvas.style) {
      els.timelineCanvas.style.width = `${totalCanvasWidthPx}px`;
    }
    if (els.timelineAxisTrack.style) {
      els.timelineAxisTrack.style.width = `${trackWidthPx}px`;
    }

    // 1. Compute ticks and gridlines
    const tickStepMs = chooseTimelineTickStepMs(spanMs, trackWidthPx);
    const tickOffsets = [];
    const firstTickMs = Math.ceil(winStartMs / tickStepMs) * tickStepMs;
    for (let t = firstTickMs; t <= winEndMs; t += tickStepMs) {
      const x = Math.round((t - winStartMs) * pxPerMs);
      if (x >= 0 && x <= trackWidthPx - 28) {
        tickOffsets.push({ ms: t, x, label: formatTimelineTickLabel(t, tickStepMs, spanMs) });
      }
    }

    const nowInWindow = Number.isFinite(nowMs) && nowMs >= winStartMs && nowMs <= winEndMs;
    const nowX = nowInWindow
      ? Math.max(0, Math.min(trackWidthPx - 2, Math.round((nowMs - winStartMs) * pxPerMs)))
      : null;

    // Render axis row
    const axisFrag = document.createDocumentFragment();
    tickOffsets.forEach((tick) => {
      const tickEl = document.createElement("span");
      tickEl.className = "tl-axis-tick";
      tickEl.style.left = `${tick.x}px`;
      tickEl.textContent = tick.label;
      axisFrag.appendChild(tickEl);
    });
    if (nowX !== null) {
      const pip = document.createElement("span");
      pip.className = "tl-now-pip";
      pip.style.left = `${nowX}px`;
      pip.setAttribute("aria-hidden", "true");
      axisFrag.appendChild(pip);
    }
    els.timelineAxisTrack.replaceChildren(axisFrag);

    // Helper to add gridlines + Now hairline to any track cell
    const appendChromeToTrack = (trackEl) => {
      tickOffsets.forEach((tick) => {
        const line = document.createElement("span");
        line.className = "tl-grid-line";
        line.style.left = `${tick.x}px`;
        line.setAttribute("aria-hidden", "true");
        trackEl.appendChild(line);
      });
      if (nowX !== null) {
        const nowLine = document.createElement("span");
        nowLine.className = "tl-now-hairline";
        nowLine.style.left = `${nowX}px`;
        nowLine.setAttribute("aria-hidden", "true");
        trackEl.appendChild(nowLine);
      }
    };

    const lanes = Array.isArray(payload.lanes) ? payload.lanes : [];
    const totalLanes = Math.max(2, lanes.length);
    const lanesFrag = document.createDocumentFragment();

    // 2. Render System lane
    const sysRow = document.createElement("div");
    sysRow.className = "timeline-row timeline-row-system";
    const sysRail = document.createElement("div");
    sysRail.className = "timeline-rail-cell timeline-rail-label is-system";
    sysRail.textContent = "System";
    const sysTrack = document.createElement("div");
    sysTrack.className = "timeline-track-cell";
    sysTrack.style.width = `${trackWidthPx}px`;
    appendChromeToTrack(sysTrack);

    const systemSpans = Array.isArray(payload.system_spans) ? payload.system_spans : [];
    systemSpans.forEach((seg) => {
      if (!seg) {
        return;
      }
      const sMs = Date.parse(seg.start);
      const eMs = Date.parse(seg.end);
      if (!Number.isFinite(sMs) || !Number.isFinite(eMs) || eMs <= sMs) {
        return;
      }
      const leftPx = Math.max(0, (sMs - winStartMs) * pxPerMs);
      const rawWidthPx = (eMs - sMs) * pxPerMs;
      const widthPx = Math.max(2, Math.min(trackWidthPx - leftPx, rawWidthPx));

      const segEl = document.createElement("div");
      const stateClass =
        seg.state === "busy_full"
          ? "is-busy-full"
          : seg.state === "busy_partial"
            ? "is-busy-partial"
            : "is-idle";
      segEl.className = `tl-sys-seg ${stateClass}`;
      segEl.setAttribute("tabindex", "0");
      segEl.setAttribute("data-system-state", seg.state || "idle");
      segEl.setAttribute("data-tooltip-compact", "true");
      segEl.style.left = `${leftPx.toFixed(1)}px`;
      segEl.style.width = `${widthPx.toFixed(1)}px`;

      const durText = formatTimelineDuration(seg.duration_sec);
      const startClock = formatTimelineClock(sMs, includeDateInTip);
      const endClock = formatTimelineClock(eMs, includeDateInTip);
      const tipText =
        seg.state === "idle"
          ? `System Idle · ${durText} (${startClock} – ${endClock})`
          : `System Active (${seg.active_crews}/${totalLanes}) · ${durText} (${startClock} – ${endClock})`;
      setCustomTooltip(segEl, tipText, tipText);
      sysTrack.appendChild(segEl);
    });

    sysRow.appendChild(sysRail);
    sysRow.appendChild(sysTrack);
    lanesFrag.appendChild(sysRow);

    // 3. Render Crew lanes
    let totalCrewSpans = 0;
    lanes.forEach((lane) => {
      if (!lane) {
        return;
      }
      const row = document.createElement("div");
      row.className = "timeline-row timeline-row-crew";
      row.setAttribute("data-crew-lane", lane.crew_id || "");

      const rail = document.createElement("div");
      rail.className = "timeline-rail-cell timeline-rail-label";
      rail.textContent = lane.crew_id || "Crew";

      const track = document.createElement("div");
      track.className = "timeline-track-cell";
      track.style.width = `${trackWidthPx}px`;
      appendChromeToTrack(track);

      const spans = Array.isArray(lane.spans) ? lane.spans : [];
      spans.forEach((sp) => {
        if (!sp) {
          return;
        }
        const sMs = Date.parse(sp.start);
        const eMs = Date.parse(sp.end);
        if (!Number.isFinite(sMs) || !Number.isFinite(eMs) || eMs <= sMs) {
          return;
        }
        totalCrewSpans += 1;
        const leftPx = Math.max(0, (sMs - winStartMs) * pxPerMs);
        const rawWidthPx = (eMs - sMs) * pxPerMs;
        const widthPx = Math.max(
          TIMELINE_BAR_MIN_WIDTH_PX,
          Math.min(trackWidthPx - leftPx, rawWidthPx)
        );

        const isFailed = String(sp.outcome || "").toLowerCase() === "failed";
        const roleClass = resolveTimelineRoleClass(sp.role);
        const roleLabel = formatTimelineRoleLabel(sp.role);
        const ticketKey = typeof sp.ticket_key === "string" ? sp.ticket_key.trim() : "";

        const bar = document.createElement("button");
        bar.type = "button";
        bar.className = `tl-bar ${roleClass}`;
        if (isFailed) {
          bar.classList.add("is-failed");
        }
        if (sp.is_live) {
          bar.classList.add("is-live");
        }
        if (ticketKey) {
          bar.classList.add("is-clickable");
          bar.setAttribute("data-ticket-key", ticketKey);
        }
        bar.setAttribute("data-crew-id", sp.crew_id || lane.crew_id || "");
        bar.setAttribute("data-stage", sp.stage || "");
        bar.setAttribute("data-tooltip-compact", "true");
        bar.style.left = `${leftPx.toFixed(1)}px`;
        bar.style.width = `${widthPx.toFixed(1)}px`;

        if (widthPx >= TIMELINE_LABEL_MIN_WIDTH_PX && ticketKey) {
          const labelSpan = document.createElement("span");
          labelSpan.className = "tl-bar-label";
          labelSpan.textContent = ticketKey;
          bar.appendChild(labelSpan);
        }

        const startClock = formatTimelineClock(sMs, includeDateInTip);
        const endClock = sp.is_live ? "Now" : formatTimelineClock(eMs, includeDateInTip);
        const durText = formatTimelineDuration(sp.duration_sec);
        const line1 = `${sp.crew_id || lane.crew_id} · ${ticketKey || sp.stage} · ${roleLabel}${isFailed ? " (Failed)" : ""}`;
        const line2 = `${startClock} – ${endClock} (${durText})`;
        const tipLines = [line1, line2];
        if (
          typeof sp.cloud_seconds === "number" &&
          typeof sp.local_seconds === "number" &&
          sp.cloud_seconds + sp.local_seconds > 0
        ) {
          const totalC = sp.cloud_seconds + sp.local_seconds;
          const cloudP = Math.round((sp.cloud_seconds / totalC) * 100);
          const localP = 100 - cloudP;
          tipLines.push(
            `Cloud ${formatTimelineDuration(sp.cloud_seconds)} (${cloudP}%) · Local ${formatTimelineDuration(sp.local_seconds)} (${localP}%)`
          );
        } else if (sp.project) {
          tipLines.push(`${sp.project} · ${sp.stage}`);
        }
        const tipText = tipLines.slice(0, 3).join("\n");
        const ariaLabel = ticketKey
          ? `${line1}, ${line2} — open in Boss tab`
          : `${line1}, ${line2}`;
        setCustomTooltip(bar, tipText, ariaLabel);

        if (ticketKey) {
          bar.addEventListener("click", (event) => {
            if (state.timeline.dragMoved) {
              if (event && typeof event.preventDefault === "function") {
                event.preventDefault();
              }
              return;
            }
            if (typeof hideDarkTooltip === "function") {
              hideDarkTooltip();
            }
            if (typeof navigateToTicketKey === "function") {
              void navigateToTicketKey(ticketKey);
            }
          });
        }

        track.appendChild(bar);
      });

      row.appendChild(rail);
      row.appendChild(track);
      lanesFrag.appendChild(row);
    });

    els.timelineLanesBody.replaceChildren(lanesFrag);
    scroller.classList.toggle("has-many-lanes", lanes.length > 4);

    if (els.timelineEmptyOverlay) {
      els.timelineEmptyOverlay.classList.toggle("hidden", totalCrewSpans > 0);
    }

    // 4. Preserve scroll position across polls (never snap back to live when viewing history)
    const maxScroll = Math.max(0, totalCanvasWidthPx - (scroller.clientWidth || 0));
    state.timeline.programmaticScroll = true;
    try {
      if (typeof options.targetScrollLeft === "number" && Number.isFinite(options.targetScrollLeft)) {
        const clamped = Math.max(0, Math.min(maxScroll, options.targetScrollLeft));
        scroller.scrollLeft = clamped;
        state.timeline.savedScrollLeft = clamped;
      } else if (state.timeline.pinnedToLive) {
        const rightEdge = state.timeline.zoom > 1 ? maxScroll : 0;
        scroller.scrollLeft = rightEdge;
        state.timeline.savedScrollLeft = rightEdge;
      } else if (preserveScroll) {
        const clamped = Math.max(0, Math.min(maxScroll, prevScrollLeft));
        scroller.scrollLeft = clamped;
        state.timeline.savedScrollLeft = clamped;
      }
    } finally {
      state.timeline.programmaticScroll = false;
    }
    updateTimelineNowButtonState();
  }

  function applyTimelineZoom(nextZoom, anchorViewportX = null) {
    if (!els.timelineScroller) {
      return;
    }
    const clampedZoom = Math.max(
      TIMELINE_MIN_ZOOM,
      Math.min(TIMELINE_MAX_ZOOM, Number(nextZoom.toFixed(3)))
    );
    if (Math.abs(clampedZoom - state.timeline.zoom) < 0.001) {
      return;
    }
    const scroller = els.timelineScroller;
    const railW = getTimelineRailWidthPx();
    const clientW = scroller.clientWidth || 1200;
    const oldTrackW = computeTimelineTrackWidthPx();
    const oldScrollLeft = scroller.scrollLeft || 0;

    // Anchor around cursor or viewport center unless pinned to live edge
    let targetScrollLeft;
    if (state.timeline.pinnedToLive && anchorViewportX === null) {
      state.timeline.zoom = clampedZoom;
      const newTrackW = computeTimelineTrackWidthPx();
      targetScrollLeft = clampedZoom > 1 ? Math.max(0, railW + newTrackW - clientW) : 0;
    } else {
      const visibleTrackW = Math.max(1, clientW - railW);
      const anchorInTrackViewport =
        anchorViewportX !== null
          ? Math.max(0, Math.min(visibleTrackW, anchorViewportX - railW))
          : visibleTrackW / 2;
      const ratio = Math.max(
        0,
        Math.min(1, (oldScrollLeft + anchorInTrackViewport) / Math.max(1, oldTrackW))
      );
      state.timeline.zoom = clampedZoom;
      const newTrackW = computeTimelineTrackWidthPx();
      targetScrollLeft = Math.round(ratio * newTrackW - anchorInTrackViewport);
      const newMaxScroll = Math.max(0, railW + newTrackW - clientW);
      if (clampedZoom <= 1.01) {
        targetScrollLeft = 0;
        state.timeline.pinnedToLive = true;
      } else {
        targetScrollLeft = Math.max(0, Math.min(newMaxScroll, targetScrollLeft));
        state.timeline.pinnedToLive = newMaxScroll - targetScrollLeft <= 16;
      }
    }

    if (state.timeline.data) {
      renderActivityTimeline(state.timeline.data, { targetScrollLeft });
    }
  }

  async function fetchTimeline(options = {}) {
    if (!els.overviewTimeline) {
      return;
    }
    const seq = ++state.timeline.fetchSeq;
    const hours = state.timeline.rangeHours;
    try {
      const response = await fetch(`/api/timeline?hours=${encodeURIComponent(String(hours))}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error(`Timeline request failed with HTTP ${response.status}`);
      }
      const data = await response.json();
      if (seq !== state.timeline.fetchSeq) {
        return;
      }
      state.timeline.data = data;
      setNotice(els.timelineNotice, null);
      renderActivityTimeline(data, { preserveScroll: options.preserveScroll !== false });
    } catch (err) {
      if (seq !== state.timeline.fetchSeq) {
        return;
      }
      const message = err instanceof Error ? err.message : "Failed to load activity timeline";
      setNotice(els.timelineNotice, message, true);
    }
  }

  function bindTimelineEvents() {
    if (!els.overviewTimeline) {
      return;
    }
    syncTimelineRangeButtons();

    if (Array.isArray(els.timelineRangeButtons)) {
      els.timelineRangeButtons.forEach((btn) => {
        if (!btn) {
          return;
        }
        btn.addEventListener("click", () => {
          const nextHours = Number(btn.dataset && btn.dataset.timelineHours);
          if (!Number.isFinite(nextHours) || nextHours < 1 || nextHours > 168) {
            return;
          }
          const wasZoomed = Math.abs((state.timeline.zoom || 1) - 1) > 0.001;
          const sameRange = state.timeline.rangeHours === nextHours;
          state.timeline.rangeHours = nextHours;
          state.timeline.zoom = 1;
          state.timeline.pinnedToLive = true;
          syncTimelineRangeButtons();
          if (wasZoomed && sameRange && state.timeline.data) {
            renderActivityTimeline(state.timeline.data, { preserveScroll: false });
          }
          void fetchTimeline({ preserveScroll: false });
        });
      });
    }

    if (els.timelineZoomIn) {
      els.timelineZoomIn.addEventListener("click", () => {
        applyTimelineZoom(state.timeline.zoom * TIMELINE_ZOOM_STEP);
      });
    }

    if (els.timelineZoomOut) {
      els.timelineZoomOut.addEventListener("click", () => {
        applyTimelineZoom(state.timeline.zoom / TIMELINE_ZOOM_STEP);
      });
    }

    if (els.timelineSnapNow) {
      els.timelineSnapNow.addEventListener("click", () => {
        state.timeline.pinnedToLive = true;
        if (els.timelineScroller) {
          const maxScroll = getTimelineMaxScrollLeft();
          state.timeline.programmaticScroll = true;
          try {
            els.timelineScroller.scrollLeft = state.timeline.zoom > 1 ? maxScroll : 0;
            state.timeline.savedScrollLeft = els.timelineScroller.scrollLeft;
          } finally {
            state.timeline.programmaticScroll = false;
          }
        }
        updateTimelineNowButtonState();
        void fetchTimeline({ silent: true, preserveScroll: false });
      });
    }

    if (els.timelineScroller) {
      const scroller = els.timelineScroller;

      const syncScrollHistoryState = () => {
        if (!(typeof scroller.clientWidth === "number" && scroller.clientWidth > 0)) {
          return;
        }
        const currentLeft = scroller.scrollLeft || 0;
        const maxScroll = getTimelineMaxScrollLeft();
        state.timeline.savedScrollLeft = currentLeft;
        if (maxScroll > 4) {
          state.timeline.pinnedToLive = maxScroll - currentLeft <= 16;
        } else {
          state.timeline.pinnedToLive = true;
        }
        updateTimelineNowButtonState();
      };

      scroller.addEventListener("scroll", () => {
        if (state.timeline.programmaticScroll) {
          return;
        }
        syncScrollHistoryState();
      });

      scroller.addEventListener(
        "wheel",
        (event) => {
          if (!event) {
            return;
          }
          if (event.ctrlKey || event.metaKey) {
            if (typeof event.preventDefault === "function") {
              event.preventDefault();
            }
            const factor = event.deltaY < 0 ? 1.25 : 1 / 1.25;
            let anchorX = null;
            if (typeof scroller.getBoundingClientRect === "function" && typeof event.clientX === "number") {
              const rect = scroller.getBoundingClientRect();
              anchorX = event.clientX - rect.left;
            }
            applyTimelineZoom(state.timeline.zoom * factor, anchorX);
            return;
          }
          if (event.shiftKey && Math.abs(event.deltaY || 0) > 0) {
            if (typeof event.preventDefault === "function") {
              event.preventDefault();
            }
            const maxScroll = getTimelineMaxScrollLeft();
            scroller.scrollLeft = Math.max(
              0,
              Math.min(maxScroll, (scroller.scrollLeft || 0) + event.deltaY)
            );
            syncScrollHistoryState();
          }
        },
        { passive: false }
      );

      scroller.addEventListener("mousedown", (event) => {
        if (!event || event.button !== 0) {
          return;
        }
        state.timeline.isDragging = true;
        state.timeline.dragMoved = false;
        state.timeline.dragStartX = event.clientX || 0;
        state.timeline.dragStartScrollLeft = scroller.scrollLeft || 0;
        scroller.classList.add("is-dragging");
      });

      const handleMouseMove = (event) => {
        if (!state.timeline.isDragging || !event) {
          return;
        }
        const dx = (event.clientX || 0) - state.timeline.dragStartX;
        if (Math.abs(dx) >= 5) {
          state.timeline.dragMoved = true;
        }
        if (state.timeline.dragMoved) {
          const maxScroll = getTimelineMaxScrollLeft();
          scroller.scrollLeft = Math.max(
            0,
            Math.min(maxScroll, state.timeline.dragStartScrollLeft - dx)
          );
          syncScrollHistoryState();
        }
      };

      const finishDrag = () => {
        if (!state.timeline.isDragging) {
          return;
        }
        state.timeline.isDragging = false;
        scroller.classList.remove("is-dragging");
        if (state.timeline.dragMoved) {
          window.setTimeout(() => {
            state.timeline.dragMoved = false;
          }, 0);
        }
      };

      if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
        window.addEventListener("mousemove", handleMouseMove);
        window.addEventListener("mouseup", finishDrag);
        window.addEventListener("resize", () => {
          if (state.timeline.data) {
            renderActivityTimeline(state.timeline.data, { preserveScroll: true });
          }
        });
      }
    }
  }

  /* ========================================================================
     Project Design Studio Wizard (TKT-0055)
     ======================================================================== */

  const DS_MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
  const DS_ALLOWED_UPLOAD_MIMES = new Set(["image/png", "image/jpeg", "image/webp"]);
  const DS_ALLOWED_UPLOAD_EXTS = /\.(png|jpe?g|webp)$/i;

  const DS_PRAGMATIC_SWATCHES = {
    dark: [
      { label: "Canvas", hex: "#0B1017" },
      { label: "Panel", hex: "#121A24" },
      { label: "Ink", hex: "#EEF3F9" },
      { label: "Accent", hex: "#1763B0" },
    ],
    light: [
      { label: "Canvas", hex: "#F5F7FB" },
      { label: "Panel", hex: "#FFFFFF" },
      { label: "Ink", hex: "#0F172A" },
      { label: "Accent", hex: "#1D5FA7" },
    ],
  };

  const DS_MOOD_PRESETS = [
    {
      id: "crisp-light-editorial",
      title: "Crisp Light Editorial",
      note: "Airy off-white surfaces, sharp serif headlines, terracotta accent.",
      defaultTheme: "light",
      paletteHexes: ["#FAFAF8", "#FFFFFF", "#171717", "#B84A27"],
      typography: "Newsreader / Inter (sharp serif headlines, clean sans body)",
      moodSummary:
        "Airy off-white editorial surface with high-contrast ink and warm vermilion accent.",
      styleRules: [
        "Generous whitespace with crisp 1px hairlines and minimal drop shadows",
        "Reserve terracotta accent strictly for primary actions and active indicators",
        "Use editorial serif for display headings and 15px readable sans for body copy",
        "Keep WCAG AA >= 4.5:1 contrast across all text, badges, and controls",
      ],
    },
    {
      id: "warm-club-brand-shop",
      title: "Warm Club / Brand Shop",
      note: "Tactile cream parchment, deep espresso ink, heritage forest green.",
      defaultTheme: "light",
      paletteHexes: ["#F7F2EA", "#FFFDF9", "#1E1915", "#1F5E4B"],
      typography: "Fraunces / Plus Jakarta Sans (warm expressive serif + geometric sans)",
      moodSummary:
        "Tactile cream parchment surfaces paired with deep espresso ink and forest green.",
      styleRules: [
        "Lead with warm cream canvas and soft paper cards with subtle warm borders",
        "Pair deep forest green primary CTAs with quiet cream secondary controls",
        "Keep card corners gently rounded (10px panel / 6px controls) and never crowded",
        "Ensure crisp >= 4.5:1 contrast for body copy and muted captions",
      ],
    },
    {
      id: "bold-industrial",
      title: "Bold Industrial",
      note: "Utilitarian graphite chassis, tabular mono, safety orange focal cues.",
      defaultTheme: "dark",
      paletteHexes: ["#111315", "#1A1E22", "#F2F4F7", "#E86A17"],
      typography: "Space Grotesk / JetBrains Mono (technical neo-grotesk + monospace)",
      moodSummary:
        "Utilitarian graphite chassis with high-visibility safety orange focal accents.",
      styleRules: [
        "Structure layouts with disciplined grid lines and tabular monospace numerals",
        "Keep radii tight and machined (6px panels, 4px controls) with uniform strokes",
        "Limit high-visibility orange strictly to one primary CTA and active focus state",
        "Maintain clear luminance separation between canvas, cards, and interactive borders",
      ],
    },
    {
      id: "minimal-consumer-app",
      title: "Minimal Consumer App",
      note: "Calm neutral cards, quiet chrome, single confident cobalt CTA.",
      defaultTheme: "light",
      paletteHexes: ["#F6F8FB", "#FFFFFF", "#111827", "#2563EB"],
      typography: "Inter / Inter (clean humanist sans with clear weight hierarchy)",
      moodSummary:
        "Calm, focused consumer interface with bright neutral cards and confident blue accent.",
      styleRules: [
        "Surface only 3-5 highest-signal actions per screen using progressive disclosure",
        "Use soft neutral elevation and subtle borders instead of heavy visual chrome",
        "Keep interactive tap targets >= 36px with obvious hover and keyboard focus rings",
        "Use a single cobalt accent for primary actions and keep secondary buttons quiet",
      ],
    },
    {
      id: "playful-retro",
      title: "Playful / Retro",
      note: "Sunlit cream canvas, crisp ink outlines, punchy berry accent.",
      defaultTheme: "light",
      paletteHexes: ["#FFF9EC", "#FFFFFF", "#1E1B2E", "#D9386B"],
      typography: "Outfit / DM Sans (friendly geometric display + crisp body sans)",
      moodSummary:
        "Cheerful sunlit cream canvas with bold ink outlines and punchy berry accents.",
      styleRules: [
        "Use tactile crisp borders and subtle offset depth without cluttering readability",
        "Balance playful berry highlights with calm neutral reading surfaces",
        "Keep badge counts disciplined (<= 3 chips per card) with matching rounded corners",
        "Preserve WCAG AA >= 4.5:1 contrast on all buttons, pills, and form inputs",
      ],
    },
    {
      id: "dark-studio",
      title: "Dark Studio",
      note: "Deep obsidian creative canvas, slate elevation, electric iris accent.",
      defaultTheme: "dark",
      paletteHexes: ["#0D0F14", "#161A22", "#F1F5F9", "#7C6AF6"],
      typography: "Sora / Inter (refined modern sans with crisp low-glare dark hierarchy)",
      moodSummary:
        "Deep obsidian studio canvas with subtle slate elevation and electric iris accent.",
      styleRules: [
        "Layer obsidian canvas, charcoal panels, and fine borders to avoid muddy dark surfaces",
        "Use iris violet sparingly for primary CTA and active highlights",
        "Keep primary text crisp off-white (#F1F5F9) and secondary text >= 4.5:1 readable",
        "Keep all dialogs viewport-bounded with clean internal scroll and zero overflow",
      ],
    },
  ];

  function getDesignPresetById(id) {
    for (const preset of DS_MOOD_PRESETS) {
      if (preset.id === id) {
        return preset;
      }
    }
    return DS_MOOD_PRESETS[DS_MOOD_PRESETS.length - 1];
  }

  function formatDesignModeLabel(mode, defaultTheme) {
    const normalizedMode = String(mode || "pragmatic").toLowerCase();
    const normalizedTheme = String(defaultTheme || "dark").toLowerCase() === "light" ? "Light" : "Dark";
    if (normalizedMode === "custom") {
      return `Custom · ${normalizedTheme}`;
    }
    return `Pragmatic · ${normalizedTheme}`;
  }

  function applyDesignModeChip(chipEl, mode, defaultTheme) {
    if (!chipEl) {
      return;
    }
    const normalizedMode = String(mode || "pragmatic").toLowerCase();
    const normalizedTheme = String(defaultTheme || "dark").toLowerCase() === "light" ? "light" : "dark";
    chipEl.textContent = formatDesignModeLabel(normalizedMode, normalizedTheme);
    chipEl.className = "ds-mode-chip";
    if (normalizedMode === "custom") {
      chipEl.classList.add("is-custom");
    } else if (normalizedTheme === "light") {
      chipEl.classList.add("is-pragmatic-light");
    } else {
      chipEl.classList.add("is-pragmatic");
    }
  }

  function findDesignDirectChildByClass(parent, className) {
    if (!parent || !parent.children) {
      return null;
    }
    const children = Array.from(parent.children);
    for (const child of children) {
      if (child && child.classList && child.classList.contains(className)) {
        return child;
      }
    }
    return null;
  }

  function findWorkspaceProjectRecord(projectName) {
    const projects =
      state.latestWorkspaces && Array.isArray(state.latestWorkspaces.projects)
        ? state.latestWorkspaces.projects
        : [];
    for (const proj of projects) {
      if (proj && proj.name === projectName) {
        return proj;
      }
    }
    return null;
  }

  function syncUiDesignerStudioLauncher(subviewBar) {
    if (!subviewBar) {
      return;
    }
    const projects =
      state.latestWorkspaces && Array.isArray(state.latestWorkspaces.projects)
        ? state.latestWorkspaces.projects
        : [];
    let launcher = findDesignDirectChildByClass(subviewBar, "ds-subview-launcher");
    let selectEl =
      launcher && typeof launcher.querySelector === "function"
        ? launcher.querySelector(".ds-subview-select")
        : null;
    let modeChip =
      launcher && typeof launcher.querySelector === "function"
        ? launcher.querySelector(".ds-mode-chip")
        : null;
    let openBtn =
      launcher && typeof launcher.querySelector === "function"
        ? launcher.querySelector(".ds-subview-open-btn")
        : null;

    if (!launcher) {
      launcher = el("div", "ds-subview-launcher");
      launcher.id = "ui-designer-studio-launcher";
      launcher.setAttribute("role", "group");
      launcher.setAttribute("aria-label", "Project Design Studio launcher");

      selectEl = el("select", "ds-subview-select");
      selectEl.id = "ui-designer-studio-project";
      selectEl.setAttribute("aria-label", "Select project for Design Studio");
      setCustomTooltip(selectEl, "Select project to configure in Design Studio");

      modeChip = el("span", "ds-mode-chip");
      modeChip.id = "ui-designer-studio-mode-chip";

      openBtn = el("button", "btn-secondary ds-subview-open-btn", "Design Studio");
      openBtn.type = "button";
      openBtn.id = "ui-designer-studio-open-btn";
      setCustomTooltip(openBtn, "Open Project Design Studio wizard");

      selectEl.addEventListener("change", () => {
        state.uiDesignerStudioProject = selectEl.value || "";
        const rec = findWorkspaceProjectRecord(state.uiDesignerStudioProject);
        applyDesignModeChip(
          modeChip,
          rec ? rec.design_mode : "pragmatic",
          rec ? rec.design_default_theme : "dark"
        );
        openBtn.disabled = !state.uiDesignerStudioProject;
      });

      openBtn.addEventListener("click", () => {
        const targetProject = state.uiDesignerStudioProject || (selectEl ? selectEl.value : "");
        if (targetProject) {
          openDesignStudioModal(targetProject, openBtn);
        }
      });

      launcher.appendChild(selectEl);
      launcher.appendChild(modeChip);
      launcher.appendChild(openBtn);
      subviewBar.appendChild(launcher);
    }

    if (!selectEl || !modeChip || !openBtn) {
      return;
    }

    const projectNames = projects.map((p) => p.name).filter(Boolean);
    if (!state.uiDesignerStudioProject || !projectNames.includes(state.uiDesignerStudioProject)) {
      const selectedArtifact = state.selectedArtifactProject && state.selectedArtifactProject["ui-designer"];
      if (selectedArtifact && projectNames.includes(selectedArtifact)) {
        state.uiDesignerStudioProject = selectedArtifact;
      } else {
        state.uiDesignerStudioProject = projectNames[0] || "";
      }
    }

    const currentOptionValues = Array.from(selectEl.options || []).map((o) => o.value);
    const needsRebuild =
      currentOptionValues.length !== projectNames.length ||
      projectNames.some((name, idx) => currentOptionValues[idx] !== name);

    if (needsRebuild) {
      clearNode(selectEl);
      if (projectNames.length === 0) {
        const emptyOpt = el("option", "", "No projects");
        emptyOpt.value = "";
        selectEl.appendChild(emptyOpt);
      } else {
        for (const name of projectNames) {
          const opt = el("option", "", name);
          opt.value = name;
          selectEl.appendChild(opt);
        }
      }
    }
    selectEl.value = state.uiDesignerStudioProject;
    selectEl.disabled = projectNames.length === 0;
    openBtn.disabled = !state.uiDesignerStudioProject;

    const activeRec = findWorkspaceProjectRecord(state.uiDesignerStudioProject);
    applyDesignModeChip(
      modeChip,
      activeRec ? activeRec.design_mode : "pragmatic",
      activeRec ? activeRec.design_default_theme : "dark"
    );
  }

  function isValidDesignExampleUrl(rawValue) {
    const trimmed = String(rawValue || "").trim();
    if (!trimmed || trimmed.length > 512 || /\s/.test(trimmed)) {
      return false;
    }
    try {
      const parsed = new URL(trimmed);
      if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
        return false;
      }
      if (!parsed.hostname || parsed.username || parsed.password) {
        return false;
      }
      return true;
    } catch (_err) {
      return false;
    }
  }

  function normalizeDesignExampleUrl(rawValue) {
    const trimmed = String(rawValue || "").trim();
    if (!trimmed || trimmed.length > 512 || /\s/.test(trimmed)) {
      return null;
    }
    let candidate = trimmed;
    if (
      !/^[a-zA-Z][a-zA-Z0-9+.-]*:(?:\/\/|[^0-9])/.test(trimmed) &&
      /^[a-zA-Z0-9-]+(\.[a-zA-Z0-9-]+)+(:[0-9]{1,5})?(\/.*)?$/.test(trimmed)
    ) {
      candidate = `${"https:"}//${trimmed}`;
    }
    return isValidDesignExampleUrl(candidate) ? candidate : null;
  }

  function syncDesignStudioBrandFrontmatterTheme(markdownText, theme) {
    const text = String(markdownText || "");
    if (!text.trim()) {
      return text;
    }
    const safeTheme = theme === "light" ? "light" : "dark";
    const match = text.match(/^---\s*\r?\n([\s\S]*?)\r?\n---\s*(?:\r?\n|$)/);
    if (!match) {
      return text;
    }
    const rawLines = match[1].split(/\r?\n/);
    const body = text.slice(match[0].length);
    let updatedTheme = false;
    const nextLines = rawLines.map((line) => {
      if (/^\s*(?:default_theme|theme)\s*:/i.test(line)) {
        updatedTheme = true;
        return `default_theme: ${safeTheme}`;
      }
      return line;
    });
    if (!updatedTheme) {
      nextLines.push(`default_theme: ${safeTheme}`);
    }
    return `---\n${nextLines.join("\n")}\n---\n${body}`;
  }

  function splitBrandFrontmatterForPreview(markdownText) {
    const text = String(markdownText || "");
    const match = text.match(/^---\s*\r?\n([\s\S]*?)\r?\n---\s*(?:\r?\n|$)/);
    if (!match) {
      return { metaEntries: [], body: text };
    }
    const metaEntries = [];
    for (const rawLine of match[1].split(/\r?\n/)) {
      const trimmed = rawLine.trim();
      if (!trimmed || trimmed.startsWith("#")) {
        continue;
      }
      const colonIdx = trimmed.indexOf(":");
      if (colonIdx <= 0) {
        continue;
      }
      const key = trimmed.slice(0, colonIdx).trim();
      const val = trimmed.slice(colonIdx + 1).trim().replace(/^["']|["']$/g, "");
      if (key && val) {
        metaEntries.push({ key, val });
      }
    }
    return {
      metaEntries,
      body: text.slice(match[0].length).replace(/^\s+/, ""),
    };
  }

  function buildSeedProposalFromStep1() {
    const ds = state.designStudio;
    const preset = getDesignPresetById(ds.mood);
    const theme = ds.customDefaultTheme === "light" ? "light" : "dark";
    const summary = ds.vibeNote.trim() || preset.moodSummary;
    const swatchesLine = preset.paletteHexes.map((hx) => `\`${hx}\``).join(", ");
    const rulesLines = preset.styleRules.map((rule) => `- ${rule}`);
    const lines = [
      "---",
      "mode: custom",
      `default_theme: ${theme}`,
      "user_theme_switch: true",
      `mood: ${preset.title}`,
      "---",
      "",
      `# Brand Brief — ${ds.project || "project"}`,
      "",
      `> ${summary}`,
      "",
      "## Palette",
      `- **Core Swatches:** ${swatchesLine}`,
      `- **Default Lighting:** \`${theme}\``,
      "",
      "## Typography",
      `- ${preset.typography}`,
      "",
      "## Style Rules",
      ...rulesLines,
    ];
    if (ds.exampleUrls.length > 0) {
      lines.push("", "## Inspiration URLs (Metadata Only)");
      for (const url of ds.exampleUrls) {
        lines.push(`- ${url}`);
      }
    }
    if (ds.refs.length > 0) {
      lines.push("", "## Reference Screenshots (`.design/refs/`)");
      for (const ref of ds.refs) {
        if (ref && ref.filename) {
          lines.push(`- \`.design/refs/${ref.filename}\``);
        }
      }
    }
    return {
      palette_hexes: [...preset.paletteHexes],
      typography: preset.typography,
      mood_summary: summary,
      style_rules: [...preset.styleRules],
      default_theme: theme,
      brand_markdown: `${lines.join("\n")}\n`,
    };
  }

  function ensureDesignProposalSeeded(forceReseed = false) {
    const ds = state.designStudio;
    if (forceReseed || !ds.proposal) {
      const seeded = buildSeedProposalFromStep1();
      ds.proposal = seeded;
      if (!ds.brandEditedManually) {
        ds.brandMarkdown = seeded.brand_markdown;
      }
    }
  }

  function setDesignStudioAlert(message, variant = "danger") {
    const ds = state.designStudio;
    ds.alertText = String(message || "").trim();
    ds.alertVariant = variant;
    renderDesignStudioAlert();
  }

  function renderDesignStudioAlert() {
    if (!els.dsAlertBanner || !els.dsAlertText) {
      return;
    }
    const ds = state.designStudio;
    if (!ds.alertText) {
      els.dsAlertBanner.classList.add("hidden");
      els.dsAlertText.textContent = "";
      return;
    }
    els.dsAlertText.textContent = ds.alertText;
    els.dsAlertBanner.className = "ds-alert";
    if (ds.alertVariant === "ok") {
      els.dsAlertBanner.classList.add("is-ok");
    } else if (ds.alertVariant === "warn") {
      els.dsAlertBanner.classList.add("is-warn");
    }
    els.dsAlertBanner.classList.remove("hidden");
  }

  function renderDesignStudioPragmaticStage() {
    const ds = state.designStudio;
    const isLight = ds.modeChoice === "pragmatic-light";
    if (els.dsPragmaticPreviewLabel) {
      els.dsPragmaticPreviewLabel.textContent = isLight
        ? "Pragmatic · Light Preview"
        : "Pragmatic · Dark Preview";
    }
    if (els.dsPragmaticMiniUi) {
      els.dsPragmaticMiniUi.classList.toggle("is-light", isLight);
      els.dsPragmaticMiniUi.classList.toggle("is-dark", !isLight);
    }
    if (els.dsPragmaticHeading) {
      els.dsPragmaticHeading.textContent = isLight
        ? "Pragmatic · Light (Default)"
        : "Pragmatic · Dark (Default)";
    }
    if (els.dsPragmaticDesc) {
      els.dsPragmaticDesc.textContent = isLight
        ? "Uses the shared Nostromo Pragmatic dual-theme tokens with Light as the initial default theme."
        : "Uses the shared Nostromo Pragmatic dual-theme tokens with Dark as the initial default theme.";
    }
    if (els.dsPragmaticFileFact) {
      clearNode(els.dsPragmaticFileFact);
      if (isLight) {
        els.dsPragmaticFileFact.appendChild(document.createTextNode("Writes minimal "));
        els.dsPragmaticFileFact.appendChild(el("code", "mono", ".design/BRAND.md"));
        els.dsPragmaticFileFact.appendChild(
          document.createTextNode(" with mode: pragmatic & default_theme: light")
        );
      } else {
        els.dsPragmaticFileFact.appendChild(document.createTextNode("Removes "));
        els.dsPragmaticFileFact.appendChild(el("code", "mono", ".design/BRAND.md"));
        els.dsPragmaticFileFact.appendChild(
          document.createTextNode(" to restore default Pragmatic Dark")
        );
      }
    }
    if (els.dsPragmaticSwatches) {
      clearNode(els.dsPragmaticSwatches);
      const swatches = isLight ? DS_PRAGMATIC_SWATCHES.light : DS_PRAGMATIC_SWATCHES.dark;
      for (const sw of swatches) {
        const item = el("span", "ds-swatch-item mono");
        const chip = el("span", "ds-swatch-chip");
        chip.style.backgroundColor = sw.hex;
        item.appendChild(chip);
        item.appendChild(document.createTextNode(`${sw.label} ${sw.hex}`));
        els.dsPragmaticSwatches.appendChild(item);
      }
    }
    if (els.dsPragmaticRestyleSwitch) {
      els.dsPragmaticRestyleSwitch.checked = Boolean(ds.createRestyleTicket);
    }
  }

  function renderDesignStudioMoodGrid() {
    if (!els.dsMoodGrid) {
      return;
    }
    const ds = state.designStudio;
    clearNode(els.dsMoodGrid);
    for (const preset of DS_MOOD_PRESETS) {
      const isSelected = ds.mood === preset.id;
      const card = el("button", `ds-mood-card${isSelected ? " is-selected" : ""}`);
      card.type = "button";
      card.setAttribute("role", "radio");
      card.setAttribute("aria-checked", String(isSelected));
      card.setAttribute("data-ds-mood", preset.id);

      const bar = el("div", "ds-mood-swatch-bar");
      bar.setAttribute("aria-hidden", "true");
      for (const hex of preset.paletteHexes) {
        const seg = el("span", "");
        seg.style.backgroundColor = hex;
        bar.appendChild(seg);
      }
      card.appendChild(bar);
      card.appendChild(el("span", "ds-mood-card-title", preset.title));
      card.appendChild(el("span", "ds-mood-card-note", preset.note));

      card.addEventListener("click", () => {
        ds.mood = preset.id;
        ds.customDefaultTheme = preset.defaultTheme;
        ds.dirty = true;
        if (ds.messages.length === 0) {
          ensureDesignProposalSeeded(true);
        }
        renderDesignStudioModal();
      });
      els.dsMoodGrid.appendChild(card);
    }

    if (els.dsVibeInput && els.dsVibeInput.value !== ds.vibeNote) {
      els.dsVibeInput.value = ds.vibeNote;
    }
    if (els.dsCustomThemeLight) {
      const isLight = ds.customDefaultTheme === "light";
      els.dsCustomThemeLight.classList.toggle("is-active", isLight);
      els.dsCustomThemeLight.setAttribute("aria-checked", String(isLight));
    }
    if (els.dsCustomThemeDark) {
      const isDark = ds.customDefaultTheme !== "light";
      els.dsCustomThemeDark.classList.toggle("is-active", isDark);
      els.dsCustomThemeDark.setAttribute("aria-checked", String(isDark));
    }
  }

  function renderDesignStudioInspiration() {
    const ds = state.designStudio;
    if (els.dsUrlList) {
      clearNode(els.dsUrlList);
      if (ds.exampleUrls.length === 0) {
        els.dsUrlList.appendChild(
          el("div", "ds-empty-hint", "Add 1-5 http(s) inspiration URLs to guide the UI Designer.")
        );
      } else {
        ds.exampleUrls.forEach((url, idx) => {
          const row = el("div", "ds-url-item");
          row.setAttribute("role", "listitem");
          const textEl = el("span", "ds-url-text mono", url);
          setCustomTooltip(textEl, url);
          row.appendChild(textEl);
          const rmBtn = el("button", "ds-remove-btn", "×");
          rmBtn.type = "button";
          rmBtn.setAttribute("aria-label", `Remove ${url}`);
          setCustomTooltip(rmBtn, "Remove URL");
          rmBtn.addEventListener("click", () => {
            ds.exampleUrls.splice(idx, 1);
            ds.dirty = true;
            if (ds.messages.length === 0 && !ds.brandEditedManually) {
              ensureDesignProposalSeeded(true);
            }
            renderDesignStudioInspiration();
            renderDesignStudioHeader();
          });
          row.appendChild(rmBtn);
          els.dsUrlList.appendChild(row);
        });
      }
    }

    if (els.dsRefGrid) {
      clearNode(els.dsRefGrid);
      if (ds.refs.length === 0) {
        els.dsRefGrid.appendChild(
          el("div", "ds-empty-hint", "No reference screenshots yet. Drop or pick PNG/JPEG/WebP.")
        );
      } else {
        for (const ref of ds.refs) {
          if (!ref || !ref.filename) {
            continue;
          }
          const tile = el("div", "ds-ref-tile");
          tile.setAttribute("role", "listitem");
          const img = el("img", "ds-ref-thumb");
          img.src = ref.url || `/api/projects/${encodeURIComponent(ds.project || "")}/design/refs/${encodeURIComponent(ref.filename)}`;
          img.alt = ref.filename;
          img.loading = "lazy";
          tile.appendChild(img);

          const cap = el("span", "ds-ref-caption mono", ref.filename);
          setCustomTooltip(cap, ref.filename);
          tile.appendChild(cap);

          const rmBtn = el("button", "ds-ref-remove-btn", "×");
          rmBtn.type = "button";
          rmBtn.setAttribute("aria-label", `Delete ${ref.filename}`);
          setCustomTooltip(rmBtn, `Remove ${ref.filename}`);
          rmBtn.addEventListener("click", () => {
            void deleteDesignStudioRef(ref.filename);
          });
          tile.appendChild(rmBtn);
          els.dsRefGrid.appendChild(tile);
        }
      }
    }
  }

  function renderDesignStudioChatAndBrief() {
    const ds = state.designStudio;
    ensureDesignProposalSeeded(false);

    if (els.dsStep3Grid) {
      els.dsStep3Grid.setAttribute("data-mobile-pane", ds.step3MobilePane || "chat");
    }
    if (els.dsStep3TabChat) {
      const active = ds.step3MobilePane !== "brief";
      els.dsStep3TabChat.classList.toggle("is-active", active);
      els.dsStep3TabChat.setAttribute("aria-pressed", String(active));
    }
    if (els.dsStep3TabBrief) {
      const active = ds.step3MobilePane === "brief";
      els.dsStep3TabBrief.classList.toggle("is-active", active);
      els.dsStep3TabBrief.setAttribute("aria-pressed", String(active));
    }

    if (els.dsChatLog) {
      clearNode(els.dsChatLog);
      if (ds.messages.length === 0) {
        els.dsChatLog.appendChild(
          el(
            "div",
            "ds-empty-hint",
            "Pick a starter prompt above or ask the UI Designer to tune colors, fonts, or rules."
          )
        );
      } else {
        for (const msg of ds.messages) {
          const bubble = el(
            "div",
            `ds-chat-bubble ${msg.role === "user" ? "is-user" : "is-assistant"}`,
            msg.content || ""
          );
          els.dsChatLog.appendChild(bubble);
        }
      }
      if (ds.chatting) {
        els.dsChatLog.appendChild(
          el("div", "ds-chat-bubble is-assistant", "UI Designer is tuning your brief…")
        );
      }
      if (typeof els.dsChatLog.scrollTop === "number" && typeof els.dsChatLog.scrollHeight === "number") {
        els.dsChatLog.scrollTop = els.dsChatLog.scrollHeight;
      }
    }

    if (els.dsChatSendBtn) {
      els.dsChatSendBtn.disabled = Boolean(ds.chatting);
      els.dsChatSendBtn.textContent = ds.chatting ? "Tuning…" : "Ask";
    }
    if (els.dsChatInput) {
      els.dsChatInput.disabled = Boolean(ds.chatting);
    }

    const prop = ds.proposal || buildSeedProposalFromStep1();
    if (els.dsBriefThemeChip) {
      els.dsBriefThemeChip.textContent =
        prop.default_theme === "light" ? "Light Default" : "Dark Default";
    }
    if (els.dsBriefSwatches) {
      clearNode(els.dsBriefSwatches);
      const hexes = Array.isArray(prop.palette_hexes) ? prop.palette_hexes : [];
      for (const hex of hexes) {
        const item = el("span", "ds-swatch-item mono");
        const chip = el("span", "ds-swatch-chip");
        chip.style.backgroundColor = hex;
        item.appendChild(chip);
        item.appendChild(document.createTextNode(hex));
        els.dsBriefSwatches.appendChild(item);
      }
    }
    if (els.dsBriefTypography) {
      els.dsBriefTypography.textContent = prop.typography || "—";
    }
    if (els.dsBriefMood) {
      els.dsBriefMood.textContent = prop.mood_summary || "—";
    }
    if (els.dsBriefRules) {
      clearNode(els.dsBriefRules);
      const rules = Array.isArray(prop.style_rules) ? prop.style_rules : [];
      for (const rule of rules) {
        els.dsBriefRules.appendChild(el("li", "", rule));
      }
    }
  }

  function renderDesignStudioStep4() {
    const ds = state.designStudio;
    ensureDesignProposalSeeded(false);
    const mdText = ds.brandMarkdown || (ds.proposal ? ds.proposal.brand_markdown : "");
    const themeLabel = ds.customDefaultTheme === "light" ? "Light" : "Dark";
    const refCount = ds.refs.length;

    if (els.dsStep4SummaryMeta) {
      els.dsStep4SummaryMeta.textContent = `Custom · ${themeLabel} · ${refCount} ref${refCount === 1 ? "" : "s"}`;
    }
    if (els.dsCustomRestyleSub) {
      els.dsCustomRestyleSub.textContent = `Creates "Restyle ${ds.project || "project"} using .design/BRAND.md" in nostromo-tickets`;
    }
    if (els.dsCustomRestyleSwitch) {
      els.dsCustomRestyleSwitch.checked = Boolean(ds.createRestyleTicket);
    }

    const isEdit = ds.brandViewMode === "edit";
    if (els.dsBrandModePreview) {
      els.dsBrandModePreview.classList.toggle("is-active", !isEdit);
      els.dsBrandModePreview.setAttribute("aria-pressed", String(!isEdit));
    }
    if (els.dsBrandModeEdit) {
      els.dsBrandModeEdit.classList.toggle("is-active", isEdit);
      els.dsBrandModeEdit.setAttribute("aria-pressed", String(isEdit));
    }
    if (els.dsBrandPreviewBox) {
      els.dsBrandPreviewBox.classList.toggle("hidden", isEdit);
      if (!isEdit) {
        clearNode(els.dsBrandPreviewBox);
        const { metaEntries, body } = splitBrandFrontmatterForPreview(mdText);
        if (metaEntries.length > 0) {
          const strip = el("div", "ds-frontmatter-strip");
          strip.setAttribute("aria-label", "Brand frontmatter metadata");
          for (const entry of metaEntries) {
            strip.appendChild(el("span", "ds-chip mono", `${entry.key}: ${entry.val}`));
          }
          els.dsBrandPreviewBox.appendChild(strip);
        }
        els.dsBrandPreviewBox.classList.add("md-prose");
        els.dsBrandPreviewBox.appendChild(
          renderMarkdownToFragment(body, "No BRAND.md draft yet.")
        );
      }
    }
    if (els.dsBrandEditTextarea) {
      els.dsBrandEditTextarea.classList.toggle("hidden", !isEdit);
      if (els.dsBrandEditTextarea.value !== mdText) {
        els.dsBrandEditTextarea.value = mdText;
      }
    }
  }

  function renderDesignStudioHeader() {
    const ds = state.designStudio;
    if (els.dsProjectNameChip) {
      els.dsProjectNameChip.textContent = ds.project || "—";
    }
    if (els.dsUnsavedBadge) {
      els.dsUnsavedBadge.classList.toggle("hidden", !ds.dirty);
    }
  }

  function renderDesignStudioModal() {
    const ds = state.designStudio;
    renderDesignStudioHeader();
    renderDesignStudioAlert();

    const isCustom = ds.modeChoice === "custom";
    for (const btn of els.dsModeButtons) {
      const active = btn.getAttribute("data-ds-mode") === ds.modeChoice;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-checked", String(active));
    }

    if (els.dsStepBar) {
      els.dsStepBar.classList.toggle("hidden", !isCustom);
      const stepBtns =
        typeof els.dsStepBar.querySelectorAll === "function"
          ? els.dsStepBar.querySelectorAll(".ds-step-btn")
          : [];
      for (const btn of stepBtns) {
        const stepNum = Number(btn.getAttribute("data-ds-step"));
        const isActive = stepNum === ds.step;
        btn.classList.toggle("is-active", isActive);
        if (isActive) {
          btn.setAttribute("aria-current", "step");
        } else {
          btn.removeAttribute("aria-current");
        }
      }
    }

    // Strictly 1 active stage visible at a time
    if (els.dsStagePragmatic) {
      els.dsStagePragmatic.classList.toggle("hidden", isCustom);
    }
    if (els.dsStageStep1) {
      els.dsStageStep1.classList.toggle("hidden", !isCustom || ds.step !== 1);
    }
    if (els.dsStageStep2) {
      els.dsStageStep2.classList.toggle("hidden", !isCustom || ds.step !== 2);
    }
    if (els.dsStageStep3) {
      els.dsStageStep3.classList.toggle("hidden", !isCustom || ds.step !== 3);
    }
    if (els.dsStageStep4) {
      els.dsStageStep4.classList.toggle("hidden", !isCustom || ds.step !== 4);
    }

    if (!isCustom) {
      renderDesignStudioPragmaticStage();
    } else if (ds.step === 1) {
      renderDesignStudioMoodGrid();
    } else if (ds.step === 2) {
      renderDesignStudioInspiration();
    } else if (ds.step === 3) {
      renderDesignStudioChatAndBrief();
    } else {
      renderDesignStudioStep4();
    }

    // Footer buttons & single primary CTA
    if (els.dsFooterBackBtn) {
      els.dsFooterBackBtn.classList.toggle("hidden", !isCustom || ds.step <= 1);
      els.dsFooterBackBtn.disabled = Boolean(ds.saving);
    }
    if (els.dsFooterHint) {
      els.dsFooterHint.textContent = ds.loading
        ? "Loading current design config…"
        : `${ds.project || "project"}/.design/BRAND.md`;
    }
    if (els.dsFooterPrimaryBtn) {
      els.dsFooterPrimaryBtn.disabled = Boolean(ds.saving || ds.loading);
      if (ds.saving) {
        els.dsFooterPrimaryBtn.textContent = "Saving…";
      } else if (!isCustom) {
        els.dsFooterPrimaryBtn.textContent = "Save Pragmatic Config";
      } else if (ds.step < 4) {
        els.dsFooterPrimaryBtn.textContent = "Next →";
      } else {
        els.dsFooterPrimaryBtn.textContent = "Save Brand Brief";
      }
    }
  }

  function applySavedDesignToDashboardState(designConfig) {
    if (!designConfig || !designConfig.project) {
      return;
    }
    const projName = designConfig.project;
    const mode = designConfig.mode || "pragmatic";
    const theme = designConfig.default_theme || "dark";

    if (state.latestWorkspaces && Array.isArray(state.latestWorkspaces.projects)) {
      let updated = false;
      for (const proj of state.latestWorkspaces.projects) {
        if (proj && proj.name === projName) {
          proj.design_mode = mode;
          proj.design_default_theme = theme;
          updated = true;
        }
      }
      if (updated) {
        renderWorkspaces(state.latestWorkspaces);
      }
    }

    if (state.projectModalOpen && state.projectModalProject === projName) {
      if (state.projectModalData) {
        state.projectModalData.design_mode = mode;
        state.projectModalData.design_default_theme = theme;
      }
      if (els.projectModalDesignChip) {
        applyDesignModeChip(els.projectModalDesignChip, mode, theme);
      }
    }

    const uiDesignerPanel = document.getElementById("panel-tab-ui-designer");
    if (
      uiDesignerPanel &&
      typeof findDesignDirectChildByClass === "function" &&
      typeof syncUiDesignerStudioLauncher === "function"
    ) {
      const subviewBar = findDesignDirectChildByClass(uiDesignerPanel, "agent-subview-bar");
      if (subviewBar) {
        syncUiDesignerStudioLauncher(subviewBar);
      }
    }
  }

  async function fetchProjectDesignConfig(projectName) {
    const ds = state.designStudio;
    ds.requestSeq += 1;
    const reqSeq = ds.requestSeq;
    ds.loading = true;
    renderDesignStudioModal();

    try {
      const response = await fetch(`/api/projects/${encodeURIComponent(projectName)}/design`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        let detail = `HTTP ${response.status}`;
        try {
          const errBody = await response.json();
          if (errBody && typeof errBody.detail === "string") {
            detail = errBody.detail;
          }
        } catch (_err) {
          // Ignore non-JSON error
        }
        throw new Error(detail);
      }
      const data = await response.json();
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== projectName) {
        return;
      }
      ds.loading = false;
      ds.refs = Array.isArray(data.refs) ? data.refs : [];
      if (data.mode === "custom") {
        ds.modeChoice = "custom";
        ds.customDefaultTheme = data.default_theme === "light" ? "light" : "dark";
        ds.brandMarkdown = typeof data.brand_markdown === "string" ? data.brand_markdown : "";
        ds.brandEditedManually = Boolean(ds.brandMarkdown.trim());
        ds.proposal = buildSeedProposalFromStep1();
        if (ds.brandMarkdown.trim()) {
          ds.proposal.brand_markdown = ds.brandMarkdown;
          const foundHexes = ds.brandMarkdown.match(/#[0-9a-fA-F]{6}\b/g);
          if (foundHexes && foundHexes.length >= 2) {
            ds.proposal.palette_hexes = [...new Set(foundHexes.map((h) => h.toUpperCase()))].slice(0, 6);
          }
        }
      } else {
        ds.modeChoice = data.default_theme === "light" ? "pragmatic-light" : "pragmatic-dark";
        ds.customDefaultTheme = data.default_theme === "light" ? "light" : "dark";
        ds.brandMarkdown = "";
        ds.brandEditedManually = false;
        ds.proposal = buildSeedProposalFromStep1();
      }
      ds.dirty = false;
      renderDesignStudioModal();
    } catch (err) {
      if (reqSeq !== ds.requestSeq || !ds.open) {
        return;
      }
      ds.loading = false;
      const msg = err instanceof Error ? err.message : "Failed to load project design configuration.";
      setDesignStudioAlert(msg, "danger");
      renderDesignStudioModal();
    }
  }

  function openDesignStudioModal(projectName, triggerEl = null) {
    const trimmed = String(projectName || "").trim();
    if (!trimmed || !els.dsBackdrop || !els.dsModal) {
      return;
    }
    hideDarkTooltip();
    const ds = state.designStudio;
    ds.open = true;
    ds.project = trimmed;
    ds.loading = true;
    ds.saving = false;
    ds.chatting = false;
    ds.uploading = false;
    ds.triggerEl = triggerEl || document.activeElement || null;
    ds.dirty = false;
    ds.step = 1;
    ds.mood = "dark-studio";
    ds.vibeNote = "";
    ds.customDefaultTheme = "dark";
    ds.exampleUrls = [];
    ds.refs = [];
    ds.messages = [];
    ds.proposal = null;
    ds.brandMarkdown = "";
    ds.brandEditedManually = false;
    ds.brandViewMode = "preview";
    ds.step3MobilePane = "chat";
    ds.createRestyleTicket = false;
    ds.alertText = "";
    ds.alertVariant = "danger";

    const known = findWorkspaceProjectRecord(trimmed);
    if (known && known.design_mode === "custom") {
      ds.modeChoice = "custom";
      ds.customDefaultTheme = known.design_default_theme === "light" ? "light" : "dark";
    } else if (known && known.design_default_theme === "light") {
      ds.modeChoice = "pragmatic-light";
    } else {
      ds.modeChoice = "pragmatic-dark";
    }

    if (
      !ds.historyPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.pushState === "function"
    ) {
      try {
        const prevState =
          window.history.state && typeof window.history.state === "object"
            ? window.history.state
            : {};
        window.history.pushState({ ...prevState, __hqDesignStudioModal: true }, "");
        ds.historyPushed = true;
      } catch (_histErr) {
        ds.historyPushed = false;
      }
    }

    els.dsBackdrop.classList.remove("hidden");
    els.dsBackdrop.setAttribute("aria-hidden", "false");
    if (document.body && document.body.classList) {
      document.body.classList.add("has-open-modal");
    }

    renderDesignStudioModal();
    if (els.dsModalClose && typeof els.dsModalClose.focus === "function") {
      els.dsModalClose.focus();
    } else if (typeof els.dsModal.focus === "function") {
      els.dsModal.focus();
    }

    void fetchProjectDesignConfig(trimmed);
  }

  function closeDesignStudioModal({ restoreFocus = true, fromPopstate = false } = {}) {
    const ds = state.designStudio;
    if (!ds.open) {
      return;
    }
    const prevTrigger = ds.triggerEl;
    ds.open = false;
    ds.loading = false;
    ds.saving = false;
    ds.chatting = false;
    ds.requestSeq += 1;
    ds.triggerEl = null;

    if (ds.historyPushed) {
      ds.historyPushed = false;
      if (
        !fromPopstate &&
        typeof window !== "undefined" &&
        window.history &&
        window.history.state &&
        typeof window.history.state === "object" &&
        window.history.state.__hqDesignStudioModal
      ) {
        if (typeof window.history.back === "function") {
          state.ignoringOverlayPopstate = true;
          try {
            window.history.back();
          } catch (_backErr) {
            state.ignoringOverlayPopstate = false;
          }
        }
      }
    }

    hideDarkTooltip();
    if (els.dsBackdrop) {
      els.dsBackdrop.classList.add("hidden");
      els.dsBackdrop.setAttribute("aria-hidden", "true");
    }
    if (document.body && document.body.classList && !state.projectModalOpen) {
      document.body.classList.remove("has-open-modal");
    }

    if (
      restoreFocus &&
      prevTrigger &&
      prevTrigger.isConnected !== false &&
      typeof prevTrigger.focus === "function"
    ) {
      prevTrigger.focus();
    }
  }

  async function uploadDesignStudioRefFiles(fileList) {
    const ds = state.designStudio;
    if (!ds.project || !fileList || fileList.length === 0) {
      return;
    }
    const reqSeq = ds.requestSeq;
    const targetProject = ds.project;
    setDesignStudioAlert("");
    ds.uploading = true;
    for (const file of Array.from(fileList)) {
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      if (!file) {
        continue;
      }
      if (file.size > DS_MAX_UPLOAD_BYTES) {
        setDesignStudioAlert(
          `${file.name || "Image"} exceeds the 5 MiB limit.`,
          "danger"
        );
        continue;
      }
      if (
        file.type &&
        !DS_ALLOWED_UPLOAD_MIMES.has(file.type.toLowerCase()) &&
        !DS_ALLOWED_UPLOAD_EXTS.test(file.name || "")
      ) {
        setDesignStudioAlert(
          `${file.name || "File"} must be PNG, JPEG, or WebP.`,
          "danger"
        );
        continue;
      }

      try {
        const formData = new FormData();
        formData.append("file", file, file.name || "ref.png");
        const response = await fetch(
          `/api/projects/${encodeURIComponent(targetProject)}/design/refs`,
          {
            method: "POST",
            body: formData,
          }
        );
        if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
          return;
        }
        if (!response.ok) {
          let detail = `Upload failed (HTTP ${response.status})`;
          try {
            const errJson = await response.json();
            if (errJson && typeof errJson.detail === "string") {
              detail = errJson.detail;
            }
          } catch (_err) {
            // Ignore
          }
          throw new Error(detail);
        }
        const savedRef = await response.json();
        if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
          return;
        }
        ds.refs.push(savedRef);
        ds.dirty = true;
        if (ds.messages.length === 0 && !ds.brandEditedManually) {
          ensureDesignProposalSeeded(true);
        }
      } catch (err) {
        if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
          return;
        }
        setDesignStudioAlert(
          err instanceof Error ? err.message : "Failed to upload reference screenshot.",
          "danger"
        );
      }
    }
    if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
      return;
    }
    ds.uploading = false;
    renderDesignStudioInspiration();
    renderDesignStudioHeader();
  }

  async function deleteDesignStudioRef(filename) {
    const ds = state.designStudio;
    if (!ds.project || !filename) {
      return;
    }
    const reqSeq = ds.requestSeq;
    const targetProject = ds.project;
    setDesignStudioAlert("");
    try {
      const response = await fetch(
        `/api/projects/${encodeURIComponent(targetProject)}/design/refs/${encodeURIComponent(filename)}`,
        {
          method: "DELETE",
          headers: { Accept: "application/json" },
        }
      );
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      if (!response.ok) {
        let detail = `Delete failed (HTTP ${response.status})`;
        try {
          const errJson = await response.json();
          if (errJson && typeof errJson.detail === "string") {
            detail = errJson.detail;
          }
        } catch (_err) {
          // Ignore
        }
        throw new Error(detail);
      }
      const data = await response.json();
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      ds.refs = Array.isArray(data.refs)
        ? data.refs
        : ds.refs.filter((r) => r && r.filename !== filename);
      ds.dirty = true;
      renderDesignStudioInspiration();
      renderDesignStudioHeader();
    } catch (err) {
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      setDesignStudioAlert(
        err instanceof Error ? err.message : "Failed to remove reference screenshot.",
        "danger"
      );
    }
  }

  async function sendDesignStudioChat(promptText) {
    const ds = state.designStudio;
    const trimmed = String(promptText || "").trim();
    if (!ds.project || !trimmed || ds.chatting) {
      return;
    }
    const reqSeq = ds.requestSeq;
    const targetProject = ds.project;
    setDesignStudioAlert("");
    ds.messages.push({ role: "user", content: trimmed });
    ds.chatting = true;
    ds.dirty = true;
    if (els.dsChatInput) {
      els.dsChatInput.value = "";
    }
    renderDesignStudioChatAndBrief();
    renderDesignStudioHeader();

    try {
      const preset = getDesignPresetById(ds.mood);
      const response = await fetch(
        `/api/projects/${encodeURIComponent(targetProject)}/design/chat`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
          },
          body: JSON.stringify({
            mood: preset.title,
            vibe_note: ds.vibeNote,
            example_urls: ds.exampleUrls,
            ref_filenames: ds.refs.map((r) => r.filename).filter(Boolean),
            messages: ds.messages,
            draft_brand: ds.brandMarkdown || (ds.proposal ? ds.proposal.brand_markdown : ""),
            default_theme: ds.customDefaultTheme,
          }),
        }
      );
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      if (!response.ok) {
        let detail = `Designer consultation failed (HTTP ${response.status})`;
        try {
          const errJson = await response.json();
          if (errJson && typeof errJson.detail === "string") {
            detail = errJson.detail;
          }
        } catch (_err) {
          // Ignore
        }
        throw new Error(detail);
      }
      const data = await response.json();
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      ds.chatting = false;
      if (typeof data.reply === "string" && data.reply.trim()) {
        ds.messages.push({ role: "assistant", content: data.reply.trim() });
      }
      if (data.proposal && typeof data.proposal === "object") {
        ds.proposal = data.proposal;
        if (data.proposal.default_theme === "light" || data.proposal.default_theme === "dark") {
          ds.customDefaultTheme = data.proposal.default_theme;
        }
        if (typeof data.proposal.brand_markdown === "string" && data.proposal.brand_markdown.trim()) {
          ds.brandMarkdown = data.proposal.brand_markdown;
          ds.brandEditedManually = false;
        }
      }
      if (data.used_fallback) {
        setDesignStudioAlert(
          "Designer returned plain text; structured brief fields were preserved automatically.",
          "warn"
        );
      }
      renderDesignStudioChatAndBrief();
    } catch (err) {
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      ds.chatting = false;
      setDesignStudioAlert(
        err instanceof Error ? err.message : "UI Designer consultation failed. Try again.",
        "danger"
      );
      renderDesignStudioChatAndBrief();
    }
  }

  async function saveDesignStudioBrand() {
    const ds = state.designStudio;
    if (!ds.project || ds.saving) {
      return;
    }
    const reqSeq = ds.requestSeq;
    const targetProject = ds.project;
    setDesignStudioAlert("");

    const isCustom = ds.modeChoice === "custom";
    const mode = isCustom ? "custom" : "pragmatic";
    const defaultTheme = isCustom
      ? ds.customDefaultTheme
      : ds.modeChoice === "pragmatic-light"
        ? "light"
        : "dark";

    let brandMarkdown = "";
    if (isCustom) {
      ensureDesignProposalSeeded(false);
      brandMarkdown =
        (els.dsBrandEditTextarea && ds.brandViewMode === "edit"
          ? els.dsBrandEditTextarea.value
          : ds.brandMarkdown) ||
        (ds.proposal ? ds.proposal.brand_markdown : "");
      if (!brandMarkdown.trim()) {
        setDesignStudioAlert("Brand brief Markdown cannot be empty.", "danger");
        return;
      }
      ds.brandMarkdown = brandMarkdown;
    }

    ds.saving = true;
    renderDesignStudioModal();

    try {
      const response = await fetch(
        `/api/projects/${encodeURIComponent(targetProject)}/design/brand`,
        {
          method: "PUT",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
          },
          body: JSON.stringify({
            mode,
            default_theme: defaultTheme,
            brand_markdown: brandMarkdown,
            create_restyle_ticket: Boolean(ds.createRestyleTicket),
          }),
        }
      );
      if (!response.ok) {
        let detail = `Save failed (HTTP ${response.status})`;
        try {
          const errJson = await response.json();
          if (errJson && typeof errJson.detail === "string") {
            detail = errJson.detail;
          }
        } catch (_err) {
          // Ignore
        }
        throw new Error(detail);
      }
      const data = await response.json();
      if (data && data.design) {
        applySavedDesignToDashboardState(data.design);
      }
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      ds.saving = false;
      ds.dirty = false;
      if (isCustom && data && data.design && typeof data.design.brand_markdown === "string") {
        ds.brandMarkdown = data.design.brand_markdown;
      }
      if (data && data.ticket_error) {
        setDesignStudioAlert(
          `Saved design config, but restyle ticket could not be queued: ${data.ticket_error}`,
          "warn"
        );
      } else if (data && data.created_ticket && data.created_ticket.ticket_key) {
        setDesignStudioAlert(
          `Saved design config and queued ${data.created_ticket.ticket_key}.`,
          "ok"
        );
      } else {
        setDesignStudioAlert(
          isCustom
            ? `Saved ${targetProject}/.design/BRAND.md.`
            : defaultTheme === "light"
              ? `Saved Pragmatic · Light default for ${targetProject}.`
              : `Restored Pragmatic · Dark default for ${targetProject}.`,
          "ok"
        );
      }
      renderDesignStudioModal();
    } catch (err) {
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      ds.saving = false;
      setDesignStudioAlert(
        err instanceof Error ? err.message : "Failed to save design configuration.",
        "danger"
      );
      renderDesignStudioModal();
    }
  }

  const secAuditUi = {
    pollTimer: null,
    fileTickets: false,
    running: false,
    modalOpen: false,
    project: "",
    reportData: null,
    viewMode: "findings",
    severityFilter: "all",
    bulkScope: "high_plus",
    fontStep: 0,
    busyAction: false,
    justStartedSlots: Object.create(null),
    lastTriggerEl: null,
  };

  function stopProjectSecurityAuditPoll() {
    if (secAuditUi.pollTimer !== null) {
      window.clearInterval(secAuditUi.pollTimer);
      secAuditUi.pollTimer = null;
    }
  }

  function formatSeveritySummaryChip(counts) {
    if (!counts || typeof counts !== "object") {
      return "Report ready";
    }
    const parts = [];
    if (counts.critical > 0) parts.push(`${counts.critical} Crit`);
    if (counts.high > 0) parts.push(`${counts.high} High`);
    if (counts.medium > 0) parts.push(`${counts.medium} Med`);
    if (counts.low > 0) parts.push(`${counts.low} Low`);
    return parts.length > 0 ? parts.join(" · ") : "0 findings";
  }

  function applySecurityAuditStatus(data) {
    if (!data) {
      return;
    }
    secAuditUi.running = Boolean(data.running);
    if (els.projectModalSecChip) {
      els.projectModalSecChip.className = "ds-mode-chip";
      if (data.running) {
        els.projectModalSecChip.classList.add("is-custom");
        els.projectModalSecChip.textContent = "Auditing…";
      } else if (data.last_exit_code && data.last_exit_code !== 0) {
        els.projectModalSecChip.textContent = "Last run failed";
      } else if (data.report_exists) {
        els.projectModalSecChip.classList.add("is-pragmatic");
        els.projectModalSecChip.textContent = formatSeveritySummaryChip(data.severity_counts);
      } else {
        els.projectModalSecChip.textContent = "Not run";
      }
    }
    if (els.projectModalSecRunBtn) {
      els.projectModalSecRunBtn.disabled = Boolean(data.running);
      els.projectModalSecRunBtn.textContent = data.running ? "Auditing…" : "Run Security Audit";
    }
    if (els.projectModalSecViewBtn) {
      els.projectModalSecViewBtn.classList.toggle("hidden", !data.report_exists);
      const total = data.severity_counts && typeof data.severity_counts.total === "number"
        ? data.severity_counts.total
        : 0;
      els.projectModalSecViewBtn.textContent =
        total > 0 ? `Open Report (${total})` : "Open Report";
    }
    if (data.running) {
      if (secAuditUi.pollTimer === null) {
        secAuditUi.pollTimer = window.setInterval(() => {
          if (state.projectModalOpen && state.projectModalProject) {
            void refreshProjectSecurityAudit(state.projectModalProject, { resetReport: false });
          } else {
            stopProjectSecurityAuditPoll();
          }
        }, 4000);
      }
    } else {
      stopProjectSecurityAuditPoll();
    }
  }

  async function refreshProjectSecurityAudit(projectName, { resetReport = false } = {}) {
    if (resetReport) {
      secAuditUi.reportData = null;
    }
    try {
      const resp = await fetch(`/api/projects/${encodeURIComponent(projectName)}/security-audit`, {
        cache: "no-store",
      });
      if (!resp.ok) {
        return;
      }
      const data = await resp.json();
      if (state.projectModalOpen && state.projectModalProject === projectName) {
        applySecurityAuditStatus(data);
      }
    } catch (_err) {
      // ignore transient poll failure
    }
  }

  async function triggerProjectSecurityAudit() {
    const projectName = state.projectModalProject;
    if (!projectName || secAuditUi.running) {
      return;
    }
    if (els.projectModalSecRunBtn) {
      els.projectModalSecRunBtn.disabled = true;
      els.projectModalSecRunBtn.textContent = "Starting…";
    }
    try {
      const resp = await fetch(`/api/projects/${encodeURIComponent(projectName)}/security-audit`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file_tickets: secAuditUi.fileTickets }),
      });
      const data = await resp.json().catch(() => null);
      if (resp.ok && data) {
        applySecurityAuditStatus(data);
        if (typeof refreshDashboard === "function") {
          void refreshDashboard({ silent: true });
        }
      } else {
        if (els.projectModalSecChip) {
          els.projectModalSecChip.textContent = (data && data.detail) || "Unable to start audit";
        }
        if (els.projectModalSecRunBtn) {
          els.projectModalSecRunBtn.disabled = false;
          els.projectModalSecRunBtn.textContent = "Run Security Audit";
        }
      }
    } catch (_err) {
      if (els.projectModalSecRunBtn) {
        els.projectModalSecRunBtn.disabled = false;
        els.projectModalSecRunBtn.textContent = "Run Security Audit";
      }
    }
  }

  function renderSecAuditMarkdown(container, mdText, fallbackText) {
    if (!container) return;
    container.className = "md-prose";
    container.textContent = "";
    container.appendChild(renderMarkdownToFragment(mdText || "", fallbackText || "Empty content."));
  }

  function setSecAuditFeedback(message, variant = "ok", ticketKeys = []) {
    if (!els.secAuditFeedback) return;
    if (!message) {
      els.secAuditFeedback.className = "alert-banner hidden";
      clearNode(els.secAuditFeedback);
      return;
    }
    const cls =
      variant === "danger"
        ? "alert-banner alert-danger"
        : variant === "warn"
          ? "alert-banner alert-warn"
          : "alert-banner alert-ok";
    els.secAuditFeedback.className = cls;
    clearNode(els.secAuditFeedback);
    els.secAuditFeedback.appendChild(el("span", "", message));
    if (Array.isArray(ticketKeys) && ticketKeys.length > 0) {
      const linksWrap = el("span", "sec-audit-feedback-links");
      for (const key of ticketKeys) {
        const btn = el("button", "workload-resource-ticket", `${key} ↗`);
        btn.type = "button";
        btn.addEventListener("click", () => {
          closeSecurityAuditModal({ restoreFocus: false });
          if (state.projectModalOpen && typeof closeProjectOverviewModal === "function") {
            closeProjectOverviewModal({ restoreFocus: false });
          }
          setActiveTab("boss");
          if (typeof navigateToTicketKey === "function") {
            void navigateToTicketKey(key);
          }
        });
        linksWrap.appendChild(btn);
      }
      els.secAuditFeedback.appendChild(linksWrap);
    }
  }

  function applySecAuditFontSize() {
    if (!els.secAuditBody) return;
    els.secAuditBody.classList.toggle("is-font-lg", secAuditUi.fontStep === 1);
    els.secAuditBody.classList.toggle("is-font-xl", secAuditUi.fontStep === 2);
    if (els.secAuditFontBtn) {
      const labels = ["A+", "A++", "A"];
      els.secAuditFontBtn.textContent = labels[secAuditUi.fontStep] || "A+";
    }
  }

  function syncSecAuditViewButtons() {
    if (els.secAuditViewSwitch && typeof els.secAuditViewSwitch.querySelectorAll === "function") {
      const btns = els.secAuditViewSwitch.querySelectorAll("[data-sec-view]");
      for (const btn of btns) {
        const isActive = btn.getAttribute("data-sec-view") === secAuditUi.viewMode;
        btn.classList.toggle("is-active", isActive);
        btn.setAttribute("aria-pressed", String(isActive));
      }
    }
  }

  async function dispatchSecurityAuditFix({
    findingIds = [],
    allHighPlus = false,
    scope = null,
    startCrew = false,
  }) {
    const projectName = secAuditUi.project;
    if (!projectName || secAuditUi.busyAction) {
      return;
    }
    secAuditUi.busyAction = true;
    setSecAuditFeedback(
      startCrew
        ? "Creating remediation ticket(s) and starting Crew…"
        : "Creating remediation ticket(s) in nostromo-tickets…",
      "warn"
    );
    renderSecurityAuditModalBody();
    try {
      const resp = await fetch(
        `/api/projects/${encodeURIComponent(projectName)}/security-audit/fix`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            finding_ids: findingIds,
            all_high_plus: allHighPlus,
            scope,
            start_crew: startCrew,
          }),
        }
      );
      const data = await resp.json().catch(() => null);
      if (!resp.ok || !data) {
        setSecAuditFeedback(
          (data && data.detail) || `Failed to create fix ticket (HTTP ${resp.status}).`,
          "danger"
        );
      } else {
        const items = Array.isArray(data.items) ? data.items : [];
        const keys = items.map((item) => item.ticket_key).filter(Boolean);
        const parts = [];
        if (data.created_count > 0) {
          parts.push(`Created ${data.created_count} ticket${data.created_count === 1 ? "" : "s"}`);
        }
        if (data.reused_count > 0) {
          parts.push(`Linked ${data.reused_count} existing ticket${data.reused_count === 1 ? "" : "s"}`);
        }
        if (data.started_count > 0) {
          const startedSlots = items
            .filter((i) => i.crew_started)
            .map((i) => {
              if (i.ticket_key) {
                secAuditUi.justStartedSlots[String(i.ticket_key).toUpperCase()] =
                  i.crew_slot || "Crew";
              }
              return `${i.crew_slot || "Crew"} on ${i.ticket_key}`;
            });
          parts.push(`Started ${startedSlots.join(", ")}`);
        }
        if (data.queued_count > 0) {
          parts.push(
            data.started_count > 0
              ? `${data.queued_count} queued for Autopilot next`
              : `${data.queued_count} bumped & queued for Autopilot (both crew slots already busy)`
          );
        }
        setSecAuditFeedback(
          parts.length > 0 ? `${parts.join(" · ")}.` : "Action completed.",
          "ok",
          keys
        );
        await fetchSecurityAuditReportData(projectName);
        if (typeof refreshDashboard === "function") {
          void refreshDashboard({ silent: true });
        }
      }
    } catch (err) {
      setSecAuditFeedback(
        err instanceof Error ? err.message : "Network error while dispatching fix.",
        "danger"
      );
    } finally {
      secAuditUi.busyAction = false;
      renderSecurityAuditModalBody();
    }
  }

  function renderSecurityAuditModalBody() {
    if (!els.secAuditBody) return;
    syncSecAuditViewButtons();
    applySecAuditFontSize();

    const data = secAuditUi.reportData;
    if (!data) {
      replaceNodeChildren(els.secAuditBody, el("div", "empty-state", "Loading security audit report…"));
      return;
    }

    const findings = Array.isArray(data.findings) ? data.findings : [];
    const counts = data.severity_counts || {
      critical: 0,
      high: 0,
      medium: 0,
      low: 0,
      info: 0,
      total: findings.length,
    };

    const highPlusCount = Number(counts.critical || 0) + Number(counts.high || 0);
    const medPlusCount = highPlusCount + Number(counts.medium || 0);
    const allCount = Number(counts.total || findings.length);
    const scopeCounts = {
      high_plus: highPlusCount,
      medium_plus: medPlusCount,
      all: allCount,
    };
    const scopeLabels = {
      high_plus: "High+",
      medium_plus: "Med+",
      all: "All",
    };
    const activeScope = scopeLabels[secAuditUi.bulkScope] ? secAuditUi.bulkScope : "high_plus";
    const activeScopeCount = scopeCounts[activeScope] || 0;

    if (els.secAuditScopeSwitch && typeof els.secAuditScopeSwitch.querySelectorAll === "function") {
      const sBtns = els.secAuditScopeSwitch.querySelectorAll("[data-sec-scope]");
      for (const btn of sBtns) {
        const key = btn.getAttribute("data-sec-scope");
        const isActive = key === activeScope;
        btn.classList.toggle("is-active", isActive);
        btn.setAttribute("aria-pressed", String(isActive));
        if (key && scopeLabels[key] !== undefined) {
          btn.textContent = `${scopeLabels[key]} (${scopeCounts[key] || 0})`;
        }
      }
    }

    if (els.secAuditTicketsHighBtn) {
      els.secAuditTicketsHighBtn.disabled = secAuditUi.busyAction || activeScopeCount === 0;
      els.secAuditTicketsHighBtn.textContent =
        activeScopeCount > 0 ? `Create Tickets (${activeScopeCount})` : "No Findings";
    }
    if (els.secAuditFixHighBtn) {
      els.secAuditFixHighBtn.disabled = secAuditUi.busyAction || activeScopeCount === 0;
      els.secAuditFixHighBtn.textContent =
        activeScopeCount > 0 ? `Fix ${scopeLabels[activeScope]} (${activeScopeCount})` : "Fix All";
    }

    if (els.secAuditSeverityFilters) {
      const filterSpecs = [
        { key: "all", label: `All (${counts.total || findings.length})` },
        { key: "critical", label: `Critical (${counts.critical || 0})` },
        { key: "high", label: `High (${counts.high || 0})` },
        { key: "medium", label: `Medium (${counts.medium || 0})` },
        { key: "low", label: `Low (${counts.low || 0})` },
      ];
      if ((counts.info || 0) > 0) {
        filterSpecs.push({ key: "info", label: `Info (${counts.info})` });
      }
      const fNodes = filterSpecs.map((spec) => {
        const isActive = secAuditUi.severityFilter === spec.key;
        const btn = el(
          "button",
          `sec-audit-filter-btn${isActive ? " is-active" : ""}`,
          spec.label
        );
        btn.type = "button";
        btn.setAttribute("aria-pressed", String(isActive));
        btn.addEventListener("click", () => {
          secAuditUi.severityFilter = spec.key;
          secAuditUi.viewMode = "findings";
          renderSecurityAuditModalBody();
        });
        return btn;
      });
      replaceNodeChildren(els.secAuditSeverityFilters, ...fNodes);
    }

    if (secAuditUi.viewMode === "full") {
      const fullWrap = el("div", "sec-audit-full-report");
      const prose = el("div", "md-prose");
      renderSecAuditMarkdown(prose, data.content || "", "Security audit report is empty.");
      fullWrap.appendChild(prose);
      replaceNodeChildren(els.secAuditBody, fullWrap);
      return;
    }

    const filtered =
      secAuditUi.severityFilter === "all"
        ? findings
        : findings.filter((f) => f.severity === secAuditUi.severityFilter);

    if (filtered.length === 0) {
      replaceNodeChildren(
        els.secAuditBody,
        el(
          "div",
          "empty-state",
          findings.length === 0
            ? "No structured findings parsed — switch to Full Report to inspect SECURITY_AUDIT.md."
            : `No ${secAuditUi.severityFilter} severity findings in this report.`
        )
      );
      return;
    }

    const listEl = el("div", "sec-audit-findings-list");
    for (const finding of filtered) {
      const sev = String(finding.severity || "info").toLowerCase();
      const card = el("article", `sec-finding-card is-sev-${sev}`);

      const head = el("div", "sec-finding-head");
      const titleWrap = el("div", "sec-finding-title-wrap");
      titleWrap.appendChild(el("span", `sec-finding-sev is-${sev}`, sev.toUpperCase()));
      titleWrap.appendChild(el("h3", "sec-finding-title", finding.title || "Finding"));
      head.appendChild(titleWrap);

      const actions = el("div", "sec-finding-actions");
      const existingKey = finding.existing_ticket_id;
      const existingStatus = String(finding.existing_ticket_status || "").toLowerCase();
      const liveRunMap = Object.create(null);
      if (typeof getLiveCrewRuns === "function") {
        for (const run of getLiveCrewRuns()) {
          if (run && run.ticket_key) {
            liveRunMap[String(run.ticket_key).toUpperCase()] = run.crew_id || "Crew";
          }
        }
      }
      const runningSlot = existingKey
        ? liveRunMap[String(existingKey).toUpperCase()] ||
          secAuditUi.justStartedSlots[String(existingKey).toUpperCase()] ||
          null
        : null;

      if (existingKey) {
        const tktBtn = el(
          "button",
          "workload-resource-ticket",
          `${existingKey}${runningSlot ? ` · ${runningSlot}` : existingStatus ? ` · ${existingStatus}` : ""} ↗`
        );
        tktBtn.type = "button";
        setCustomTooltip(tktBtn, `Inspect ${existingKey} in Boss tab`);
        tktBtn.addEventListener("click", () => {
          closeSecurityAuditModal({ restoreFocus: false });
          if (state.projectModalOpen && typeof closeProjectOverviewModal === "function") {
            closeProjectOverviewModal({ restoreFocus: false });
          }
          setActiveTab("boss");
          if (typeof navigateToTicketKey === "function") {
            void navigateToTicketKey(existingKey);
          }
        });
        actions.appendChild(tktBtn);
      } else {
        const createBtn = el("button", "btn-secondary sec-finding-btn", "Create Ticket");
        createBtn.type = "button";
        createBtn.disabled = secAuditUi.busyAction;
        setCustomTooltip(createBtn, "Create a bugfix ticket for this finding in nostromo-tickets");
        createBtn.addEventListener("click", () => {
          void dispatchSecurityAuditFix({ findingIds: [finding.id], startCrew: false });
        });
        actions.appendChild(createBtn);
      }

      if (runningSlot) {
        actions.appendChild(el("span", "badge badge-info is-live-running", `Running (${runningSlot})`));
      } else if (!existingKey || (existingStatus !== "done" && existingStatus !== "in_progress")) {
        const fixBtn = el(
          "button",
          "btn-accent sec-finding-btn",
          existingKey ? "Start Crew" : "Fix Now"
        );
        fixBtn.type = "button";
        fixBtn.disabled = secAuditUi.busyAction;
        setCustomTooltip(
          fixBtn,
          existingKey
            ? `Bump ${existingKey} and launch a Crew to fix it`
            : "Create ticket, bump to #1, and launch a Crew to fix this finding"
        );
        fixBtn.addEventListener("click", () => {
          void dispatchSecurityAuditFix({ findingIds: [finding.id], startCrew: true });
        });
        actions.appendChild(fixBtn);
      }

      head.appendChild(actions);
      card.appendChild(head);

      if (finding.location || finding.category) {
        const meta = el("div", "sec-finding-meta");
        if (finding.location) {
          const cleanLoc = String(finding.location).replace(/`/g, "").trim();
          const shortLoc = cleanLoc.length > 130 ? `${cleanLoc.slice(0, 129).trimEnd()}…` : cleanLoc;
          const locSpan = el("span", "sec-finding-location mono", shortLoc);
          if (cleanLoc.length > 130) {
            setCustomTooltip(locSpan, cleanLoc);
          }
          meta.appendChild(locSpan);
        }
        if (finding.category) {
          const cleanCat = String(finding.category).replace(/`/g, "").trim();
          meta.appendChild(el("span", "", cleanCat));
        }
        card.appendChild(meta);
      }

      const details = document.createElement("details");
      details.className = "sec-finding-details";
      const summary = document.createElement("summary");
      summary.textContent = "Root Cause, Impact & Remediation Code";
      details.appendChild(summary);

      const proseWrap = el("div", "sec-finding-prose");
      const prose = el("div", "md-prose");
      renderSecAuditMarkdown(prose, finding.body_markdown || "", "No details provided.");
      proseWrap.appendChild(prose);
      details.appendChild(proseWrap);
      card.appendChild(details);

      listEl.appendChild(card);
    }

    replaceNodeChildren(els.secAuditBody, listEl);
  }

  async function fetchSecurityAuditReportData(projectName) {
    const resp = await fetch(
      `/api/projects/${encodeURIComponent(projectName)}/security-audit/report`,
      { cache: "no-store" }
    );
    if (!resp.ok) {
      const errData = await resp.json().catch(() => null);
      throw new Error((errData && errData.detail) || `Unable to load audit report (${resp.status})`);
    }
    const data = await resp.json();
    secAuditUi.reportData = data;
    if (els.secAuditProjectBadge) {
      els.secAuditProjectBadge.textContent = data.project || projectName;
    }
    if (els.secAuditUpdatedMeta) {
      els.secAuditUpdatedMeta.textContent = data.updated_at
        ? `Updated ${data.updated_at.replace("T", " ").slice(0, 19)} UTC`
        : "SECURITY_AUDIT.md";
    }
    return data;
  }

  async function openProjectSecurityAuditReport(projectOverride = null, triggerEl = null) {
    const projectName = projectOverride || state.projectModalProject;
    if (!projectName || !els.secAuditBackdrop || !els.secAuditModal) {
      return;
    }
    secAuditUi.project = projectName;
    secAuditUi.modalOpen = true;
    secAuditUi.viewMode = "findings";
    secAuditUi.severityFilter = "all";
    secAuditUi.reportData = null;
    secAuditUi.lastTriggerEl = triggerEl || els.projectModalSecViewBtn || null;
    setSecAuditFeedback("");
    if (els.secAuditProjectBadge) {
      els.secAuditProjectBadge.textContent = projectName;
    }
    if (els.secAuditUpdatedMeta) {
      els.secAuditUpdatedMeta.textContent = "Loading…";
    }
    els.secAuditBackdrop.classList.remove("hidden");
    els.secAuditBackdrop.setAttribute("aria-hidden", "false");
    renderSecurityAuditModalBody();
    if (typeof els.secAuditModal.focus === "function") {
      els.secAuditModal.focus();
    }
    try {
      await fetchSecurityAuditReportData(projectName);
      if (secAuditUi.modalOpen && secAuditUi.project === projectName) {
        renderSecurityAuditModalBody();
      }
    } catch (err) {
      setSecAuditFeedback(
        err instanceof Error ? err.message : "Failed to load security audit report.",
        "danger"
      );
      if (els.secAuditBody) {
        replaceNodeChildren(
          els.secAuditBody,
          el("div", "empty-state", "Unable to load SECURITY_AUDIT.md.")
        );
      }
    }
  }

  function closeSecurityAuditModal({ restoreFocus = true } = {}) {
    secAuditUi.modalOpen = false;
    if (els.secAuditBackdrop) {
      els.secAuditBackdrop.classList.add("hidden");
      els.secAuditBackdrop.setAttribute("aria-hidden", "true");
    }
    if (restoreFocus && secAuditUi.lastTriggerEl && typeof secAuditUi.lastTriggerEl.focus === "function") {
      secAuditUi.lastTriggerEl.focus();
    }
  }

  function bindDesignStudioEvents() {
    if (els.projectModalSecTicketsToggle) {
      els.projectModalSecTicketsToggle.addEventListener("click", () => {
        secAuditUi.fileTickets = !secAuditUi.fileTickets;
        els.projectModalSecTicketsToggle.classList.toggle("is-active", secAuditUi.fileTickets);
        els.projectModalSecTicketsToggle.setAttribute(
          "aria-pressed",
          secAuditUi.fileTickets ? "true" : "false"
        );
        els.projectModalSecTicketsToggle.textContent = secAuditUi.fileTickets
          ? "Report + Tickets"
          : "Report only";
      });
    }
    if (els.projectModalSecRunBtn) {
      els.projectModalSecRunBtn.addEventListener("click", () => {
        void triggerProjectSecurityAudit();
      });
    }
    if (els.projectModalSecViewBtn) {
      els.projectModalSecViewBtn.addEventListener("click", () => {
        void openProjectSecurityAuditReport(state.projectModalProject, els.projectModalSecViewBtn);
      });
    }
    if (els.secAuditClose) {
      els.secAuditClose.addEventListener("click", () => {
        closeSecurityAuditModal({ restoreFocus: true });
      });
    }
    if (els.secAuditBackdrop) {
      els.secAuditBackdrop.addEventListener("click", (event) => {
        if (event && event.target === els.secAuditBackdrop) {
          if (Date.now() - lastModalWindowInteractAt < 250) {
            return;
          }
          closeSecurityAuditModal({ restoreFocus: true });
        }
      });
    }
    if (els.secAuditFontBtn) {
      els.secAuditFontBtn.addEventListener("click", () => {
        secAuditUi.fontStep = (secAuditUi.fontStep + 1) % 3;
        applySecAuditFontSize();
      });
    }
    if (els.secAuditViewSwitch && typeof els.secAuditViewSwitch.querySelectorAll === "function") {
      const vBtns = els.secAuditViewSwitch.querySelectorAll("[data-sec-view]");
      for (const btn of vBtns) {
        btn.addEventListener("click", () => {
          const mode = btn.getAttribute("data-sec-view");
          if (mode === "findings" || mode === "full") {
            secAuditUi.viewMode = mode;
            renderSecurityAuditModalBody();
          }
        });
      }
    }
    if (els.secAuditScopeSwitch && typeof els.secAuditScopeSwitch.querySelectorAll === "function") {
      const sBtns = els.secAuditScopeSwitch.querySelectorAll("[data-sec-scope]");
      for (const btn of sBtns) {
        btn.addEventListener("click", () => {
          const nextScope = btn.getAttribute("data-sec-scope");
          if (nextScope === "high_plus" || nextScope === "medium_plus" || nextScope === "all") {
            secAuditUi.bulkScope = nextScope;
            renderSecurityAuditModalBody();
          }
        });
      }
    }
    if (els.secAuditTicketsHighBtn) {
      els.secAuditTicketsHighBtn.addEventListener("click", () => {
        void dispatchSecurityAuditFix({ scope: secAuditUi.bulkScope, startCrew: false });
      });
    }
    if (els.secAuditFixHighBtn) {
      els.secAuditFixHighBtn.addEventListener("click", () => {
        void dispatchSecurityAuditFix({ scope: secAuditUi.bulkScope, startCrew: true });
      });
    }

    if (els.projectModalOpenDesignStudio) {
      els.projectModalOpenDesignStudio.addEventListener("click", () => {
        if (state.projectModalProject) {
          openDesignStudioModal(state.projectModalProject, els.projectModalOpenDesignStudio);
        }
      });
    }

    if (els.dsModalClose) {
      els.dsModalClose.addEventListener("click", () => {
        closeDesignStudioModal({ restoreFocus: true });
      });
    }

    if (els.dsFooterCancelBtn) {
      els.dsFooterCancelBtn.addEventListener("click", () => {
        closeDesignStudioModal({ restoreFocus: true });
      });
    }

    if (els.dsBackdrop) {
      els.dsBackdrop.addEventListener("click", (event) => {
        if (event && event.target === els.dsBackdrop) {
          closeDesignStudioModal({ restoreFocus: true });
        }
      });
    }

    if (els.dsAlertDismiss) {
      els.dsAlertDismiss.addEventListener("click", () => {
        setDesignStudioAlert("");
      });
    }

    for (const btn of els.dsModeButtons) {
      btn.addEventListener("click", () => {
        const nextMode = btn.getAttribute("data-ds-mode");
        if (!nextMode || state.designStudio.modeChoice === nextMode) {
          return;
        }
        state.designStudio.modeChoice = nextMode;
        state.designStudio.dirty = true;
        setDesignStudioAlert("");
        if (nextMode === "custom") {
          ensureDesignProposalSeeded(false);
        }
        renderDesignStudioModal();
      });
    }

    if (els.dsStepBar && typeof els.dsStepBar.querySelectorAll === "function") {
      const stepBtns = els.dsStepBar.querySelectorAll(".ds-step-btn");
      for (const btn of stepBtns) {
        btn.addEventListener("click", () => {
          const stepNum = Number(btn.getAttribute("data-ds-step"));
          if (stepNum >= 1 && stepNum <= 4) {
            state.designStudio.step = stepNum;
            setDesignStudioAlert("");
            renderDesignStudioModal();
          }
        });
      }
    }

    if (els.dsVibeInput) {
      els.dsVibeInput.addEventListener("input", () => {
        state.designStudio.vibeNote = els.dsVibeInput.value || "";
        state.designStudio.dirty = true;
        if (state.designStudio.messages.length === 0 && !state.designStudio.brandEditedManually) {
          ensureDesignProposalSeeded(true);
        }
        renderDesignStudioHeader();
      });
    }

    if (els.dsCustomThemeLight) {
      els.dsCustomThemeLight.addEventListener("click", () => {
        state.designStudio.customDefaultTheme = "light";
        state.designStudio.dirty = true;
        if (state.designStudio.messages.length === 0 && !state.designStudio.brandEditedManually) {
          ensureDesignProposalSeeded(true);
        } else {
          if (state.designStudio.brandMarkdown) {
            state.designStudio.brandMarkdown = syncDesignStudioBrandFrontmatterTheme(
              state.designStudio.brandMarkdown,
              "light"
            );
          }
          if (state.designStudio.proposal) {
            state.designStudio.proposal.default_theme = "light";
            state.designStudio.proposal.brand_markdown = syncDesignStudioBrandFrontmatterTheme(
              state.designStudio.proposal.brand_markdown,
              "light"
            );
          }
        }
        renderDesignStudioModal();
      });
    }

    if (els.dsCustomThemeDark) {
      els.dsCustomThemeDark.addEventListener("click", () => {
        state.designStudio.customDefaultTheme = "dark";
        state.designStudio.dirty = true;
        if (state.designStudio.messages.length === 0 && !state.designStudio.brandEditedManually) {
          ensureDesignProposalSeeded(true);
        } else {
          if (state.designStudio.brandMarkdown) {
            state.designStudio.brandMarkdown = syncDesignStudioBrandFrontmatterTheme(
              state.designStudio.brandMarkdown,
              "dark"
            );
          }
          if (state.designStudio.proposal) {
            state.designStudio.proposal.default_theme = "dark";
            state.designStudio.proposal.brand_markdown = syncDesignStudioBrandFrontmatterTheme(
              state.designStudio.proposal.brand_markdown,
              "dark"
            );
          }
        }
        renderDesignStudioModal();
      });
    }

    if (els.dsUrlForm && els.dsUrlInput) {
      els.dsUrlForm.addEventListener("submit", (event) => {
        if (event && typeof event.preventDefault === "function") {
          event.preventDefault();
        }
        const raw = (els.dsUrlInput.value || "").trim();
        if (!raw) {
          return;
        }
        const normalizedUrl = normalizeDesignExampleUrl(raw);
        if (!normalizedUrl) {
          setDesignStudioAlert("Enter a valid HTTP(S) inspiration URL (e.g. linear.app).", "danger");
          return;
        }
        if (state.designStudio.exampleUrls.length >= 12) {
          setDesignStudioAlert("Up to 12 example URLs are allowed.", "warn");
          return;
        }
        if (!state.designStudio.exampleUrls.includes(normalizedUrl)) {
          state.designStudio.exampleUrls.push(normalizedUrl);
          state.designStudio.dirty = true;
          if (state.designStudio.messages.length === 0 && !state.designStudio.brandEditedManually) {
            ensureDesignProposalSeeded(true);
          }
        }
        els.dsUrlInput.value = "";
        setDesignStudioAlert("");
        renderDesignStudioInspiration();
        renderDesignStudioHeader();
      });
    }

    if (els.dsRefDropzone && els.dsRefFileInput) {
      els.dsRefDropzone.addEventListener("click", () => {
        els.dsRefFileInput.click();
      });
      els.dsRefDropzone.addEventListener("keydown", (event) => {
        if (event && (event.key === "Enter" || event.key === " ")) {
          event.preventDefault();
          els.dsRefFileInput.click();
        }
      });
      els.dsRefDropzone.addEventListener("dragover", (event) => {
        if (event && typeof event.preventDefault === "function") {
          event.preventDefault();
        }
        els.dsRefDropzone.classList.add("is-dragover");
      });
      els.dsRefDropzone.addEventListener("dragleave", () => {
        els.dsRefDropzone.classList.remove("is-dragover");
      });
      els.dsRefDropzone.addEventListener("drop", (event) => {
        if (event && typeof event.preventDefault === "function") {
          event.preventDefault();
        }
        els.dsRefDropzone.classList.remove("is-dragover");
        const files = event && event.dataTransfer ? event.dataTransfer.files : null;
        if (files && files.length > 0) {
          void uploadDesignStudioRefFiles(files);
        }
      });
      els.dsRefFileInput.addEventListener("change", () => {
        if (els.dsRefFileInput.files && els.dsRefFileInput.files.length > 0) {
          void uploadDesignStudioRefFiles(els.dsRefFileInput.files);
          els.dsRefFileInput.value = "";
        }
      });
    }

    if (els.dsStageStep3 && typeof els.dsStageStep3.querySelectorAll === "function") {
      const starterChips = els.dsStageStep3.querySelectorAll(".ds-starter-chip");
      for (const chip of starterChips) {
        chip.addEventListener("click", () => {
          const prompt = chip.getAttribute("data-ds-prompt") || chip.textContent || "";
          void sendDesignStudioChat(prompt);
        });
      }
    }

    if (els.dsChatForm && els.dsChatInput) {
      els.dsChatForm.addEventListener("submit", (event) => {
        if (event && typeof event.preventDefault === "function") {
          event.preventDefault();
        }
        void sendDesignStudioChat(els.dsChatInput.value || "");
      });
    }

    if (els.dsStep3TabChat) {
      els.dsStep3TabChat.addEventListener("click", () => {
        state.designStudio.step3MobilePane = "chat";
        renderDesignStudioChatAndBrief();
      });
    }

    if (els.dsStep3TabBrief) {
      els.dsStep3TabBrief.addEventListener("click", () => {
        state.designStudio.step3MobilePane = "brief";
        renderDesignStudioChatAndBrief();
      });
    }

    if (els.dsBrandModePreview) {
      els.dsBrandModePreview.addEventListener("click", () => {
        if (els.dsBrandEditTextarea && state.designStudio.brandViewMode === "edit") {
          state.designStudio.brandMarkdown = els.dsBrandEditTextarea.value;
        }
        state.designStudio.brandViewMode = "preview";
        renderDesignStudioStep4();
      });
    }

    if (els.dsBrandModeEdit) {
      els.dsBrandModeEdit.addEventListener("click", () => {
        state.designStudio.brandViewMode = "edit";
        renderDesignStudioStep4();
      });
    }

    if (els.dsBrandEditTextarea) {
      els.dsBrandEditTextarea.addEventListener("input", () => {
        state.designStudio.brandMarkdown = els.dsBrandEditTextarea.value;
        state.designStudio.brandEditedManually = true;
        state.designStudio.dirty = true;
        renderDesignStudioHeader();
      });
    }

    if (els.dsPragmaticRestyleSwitch) {
      els.dsPragmaticRestyleSwitch.addEventListener("change", () => {
        state.designStudio.createRestyleTicket = Boolean(els.dsPragmaticRestyleSwitch.checked);
      });
    }

    if (els.dsCustomRestyleSwitch) {
      els.dsCustomRestyleSwitch.addEventListener("change", () => {
        state.designStudio.createRestyleTicket = Boolean(els.dsCustomRestyleSwitch.checked);
      });
    }

    if (els.dsFooterBackBtn) {
      els.dsFooterBackBtn.addEventListener("click", () => {
        if (state.designStudio.modeChoice === "custom" && state.designStudio.step > 1) {
          state.designStudio.step -= 1;
          setDesignStudioAlert("");
          renderDesignStudioModal();
        }
      });
    }

    if (els.dsFooterPrimaryBtn) {
      els.dsFooterPrimaryBtn.addEventListener("click", () => {
        const ds = state.designStudio;
        if (ds.modeChoice === "custom" && ds.step < 4) {
          ds.step += 1;
          setDesignStudioAlert("");
          renderDesignStudioModal();
        } else {
          void saveDesignStudioBrand();
        }
      });
    }
  }

  setActiveTab(resolveInitialTabFromHash(), { updateHash: false });
  bindEvents();
  applyAutoRefreshSchedule();
  void refreshDashboard();
})();
