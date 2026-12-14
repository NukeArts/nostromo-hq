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
    latestAuditLoops: null,
    latestAutopilot: null,
    auditLoopsMeta: {
      selectedKey: null,
      userExpanded: null,
      hadActive: false,
      stoppingKeys: new Set(),
      stopMutationSeq: 0,
      expandedAlertKeys: new Set(),
      inlineError: null,
      inlineErrorKey: null,
    },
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
    bossOvernightTicketIds: new Set(),
    overnightPool: null,
    overnightPoolBusy: false,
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
    dependenciesModalOpen: false,
    dependenciesHistoryPushed: false,
    usageQuotasModalOpen: false,
    usageQuotasHistoryPushed: false,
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
    headerPowerProfileSwitch: document.getElementById("header-power-profile-switch"),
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
    overviewAuditLoopsStrip: document.getElementById("overview-audit-loops-strip"),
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
    bossAuditLoopsMeta: document.getElementById("boss-audit-loops-meta"),
    bossAuditLoopsDot: document.getElementById("boss-audit-loops-dot"),
    bossAuditLoopsTitle: document.getElementById("boss-audit-loops-title"),
    bossAuditLoopsSummary: document.getElementById("boss-audit-loops-summary"),
    bossAuditLoopsBadge: document.getElementById("boss-audit-loops-badge"),
    bossAuditLoopsToggle: document.getElementById("boss-audit-loops-toggle"),
    bossAuditLoopsBody: document.getElementById("boss-audit-loops-body"),
    bossAuditLoopsList: document.getElementById("boss-audit-loops-list"),
    bossAuditLoopsStage: document.getElementById("boss-audit-loops-stage"),
    bossAuditLoopsSvgFrame: document.getElementById("boss-audit-loops-svg-frame"),
    bossAuditLoopsDetailBar: document.getElementById("boss-audit-loops-detail-bar"),
    bossAuditLoopsAlert: document.getElementById("boss-audit-loops-alert"),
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
    bossOvernightTicketBtn: document.getElementById("boss-overnight-ticket-btn"),
    overnightPoolBar: document.getElementById("overview-overnight-pool-bar"),
    overnightPoolStatusBadge: document.getElementById("overnight-pool-status-badge"),
    overnightPoolCount: document.getElementById("overnight-pool-count"),
    overnightWindowTrigger: document.getElementById("overnight-window-trigger"),
    overnightWindowLabel: document.getElementById("overnight-window-label"),
    overnightWindowPopover: document.getElementById("overnight-window-popover"),
    overnightPopoverDuration: document.getElementById("overnight-popover-duration"),
    overnightVisualSegA: document.getElementById("overnight-visual-seg-a"),
    overnightVisualSegB: document.getElementById("overnight-visual-seg-b"),
    overnightStartDec: document.getElementById("overnight-start-dec"),
    overnightStartInc: document.getElementById("overnight-start-inc"),
    overnightStartDisplay: document.getElementById("overnight-start-display"),
    overnightEndDec: document.getElementById("overnight-end-dec"),
    overnightEndInc: document.getElementById("overnight-end-inc"),
    overnightEndDisplay: document.getElementById("overnight-end-display"),
    overnightCancelWindowBtn: document.getElementById("overnight-cancel-window-btn"),
    overnightSaveWindowBtn: document.getElementById("overnight-save-window-btn"),
    overnightActivityDeferBtn: document.getElementById("overnight-activity-defer-btn"),
    overnightScheduleBtn: document.getElementById("overnight-schedule-btn"),
    overnightRunToggleBtn: document.getElementById("overnight-run-toggle-btn"),
    bossReopenTicketBtn: document.getElementById("boss-reopen-ticket-btn"),
    bossRerunDoneWrap: document.getElementById("boss-rerun-done-wrap"),
    bossRerunDoneBtn: document.getElementById("boss-rerun-done-btn"),
    bossRerunDoneConfirm: document.getElementById("boss-rerun-done-confirm"),
    bossRerunDoneConfirmBtn: document.getElementById("boss-rerun-done-confirm-btn"),
    bossRerunDoneCancelBtn: document.getElementById("boss-rerun-done-cancel-btn"),
    bossCrewSkipToggle: document["getElementById"]("boss-crew-skip-toggle"),
    bossCrewSkipUi: document["getElementById"]("boss-crew-skip-ui"),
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
    projectModalSecLoopStrip: document.getElementById("project-modal-sec-loop-strip"),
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
    secAuditLoopStrip: document.getElementById("sec-audit-loop-strip"),
    secAuditFeedback: document.getElementById("sec-audit-feedback"),
    secAuditBody: document.getElementById("sec-audit-body"),
    projectModalRefChip: document.getElementById("project-modal-ref-chip"),
    projectModalRefTicketsToggle: document.getElementById("project-modal-ref-tickets-toggle"),
    projectModalRefViewBtn: document.getElementById("project-modal-ref-view-btn"),
    projectModalRefRunBtn: document.getElementById("project-modal-ref-run-btn"),
    projectModalRefLoopStrip: document.getElementById("project-modal-ref-loop-strip"),
    refAuditBackdrop: document.getElementById("ref-audit-backdrop"),
    refAuditModal: document.getElementById("ref-audit-modal"),
    refAuditProjectBadge: document.getElementById("ref-audit-project-badge"),
    refAuditUpdatedMeta: document.getElementById("ref-audit-updated-meta"),
    refAuditViewSwitch: document.getElementById("ref-audit-view-switch"),
    refAuditFontBtn: document.getElementById("ref-audit-font-btn"),
    refAuditClose: document.getElementById("ref-audit-close"),
    refAuditToolbar: document.getElementById("ref-audit-toolbar"),
    refAuditSeverityFilters: document.getElementById("ref-audit-severity-filters"),
    refAuditScopeSwitch: document.getElementById("ref-audit-scope-switch"),
    refAuditTicketsBtn: document.getElementById("ref-audit-tickets-btn"),
    refAuditFixBtn: document.getElementById("ref-audit-fix-btn"),
    refAuditLoopStrip: document.getElementById("ref-audit-loop-strip"),
    refAuditFeedback: document.getElementById("ref-audit-feedback"),
    refAuditBody: document.getElementById("ref-audit-body"),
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

