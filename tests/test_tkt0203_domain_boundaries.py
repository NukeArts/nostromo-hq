"""Regression guardrails for TKT-0203 single-domain JS and CSS module boundaries."""

from __future__ import annotations

from pathlib import Path

from nostromo_hq.static_assets import (
    CSS_BUNDLE_ORDER,
    JS_BUNDLE_ORDER,
    clear_static_asset_cache,
    get_bundled_css,
    get_bundled_js,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"
JS_DIR = STATIC_DIR / "js"
CSS_DIR = STATIC_DIR / "css"


def test_js_rehomed_domain_boundaries_and_order() -> None:
    """Every previously stranded JS slice lives in its cohesive domain module in exact order."""
    # Removed grab-bag files must not exist on disk or in JS_BUNDLE_ORDER
    for removed in (
        "tooltips-and-dom.js",
        "events-and-theme.js",
        "project-docs-and-uber-helpers.js",
    ):
        assert not (JS_DIR / removed).exists(), f"Removed grab-bag JS file still exists: {removed}"
        assert removed not in JS_BUNDLE_ORDER

    # Expected owner -> required symbols and forbidden stranded symbols
    ownership_checks: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
        "config-state.js": (
            ("const state = {", "const els = {", "function el("),
            ("function ensureDarkTooltipElement(", "function positionDarkTooltip("),
        ),
        "tooltips.js": (
            (
                "function ensureDarkTooltipElement(",
                "function hideDarkTooltip(",
                "function positionDarkTooltip(",
                "function showDarkTooltip(",
                "function initDarkTooltipController(",
            ),
            ("function clearNode(", "function formatHumanEnumLabel("),
        ),
        "dom-utils.js": (
            (
                "function clearNode(",
                "function replaceNodeChildren(",
                "function snapshotScrollPositions(",
            ),
            ("function showDarkTooltip(", "function formatHumanEnumLabel("),
        ),
        "text-formatters.js": (
            (
                "const TICKET_STATUS_LABELS",
                "function formatHumanEnumLabel(",
                "function splitTopLevelClauses(",
            ),
            ("function clearNode(", "function showDarkTooltip("),
        ),
        "metrics-report.js": (
            ("async function fetchMetricsReport(", "function renderMetrics("),
            ("function normalizeDirtyFiles(", "function renderUnifiedDiffLines("),
        ),
        "workspace-dirty-panel.js": (
            (
                "function normalizeDirtyFiles(",
                "function renderUnifiedDiffLines(",
                "function buildWorkspaceDirtyPanel(",
            ),
            ("function renderMetrics(",),
        ),
        "workspaces.js": (
            ("function renderWorkspaces(",),
            ("function renderOverviewTelemetryKpis(", "function resolveOverviewTelemetryMetrics("),
        ),
        "telemetry-kpis.js": (
            (
                "function syncSelectOptions(",
                "function resolveOverviewTelemetryMetrics(",
                "function renderOverviewTelemetryKpis(",
            ),
            ("function renderWorkspaces(",),
        ),
        "boss-workflow-svg.js": (
            ("function createWorkflowForkSvg(", "function renderBossWorkflowGraph("),
            (
                "function renderBossFrictionTokens(",
                "function extractMergeConflictFallbackFromContext(",
            ),
        ),
        "boss-friction-helpers.js": (
            (
                "const BOSS_FRICTION_CLAMP_CHARS",
                "function renderBossFrictionTokens(",
                "function extractMergeConflictFallbackFromContext(",
            ),
            ("function renderBossWorkflowGraph(",),
        ),
        "crew-slot-cards.js": (
            ("function buildActiveCrewSlotCard(", "function renderOverviewActiveCrews("),
            ("function computeAutopilotViewModel(", "function renderAutopilotControls("),
        ),
        "autopilot-controls.js": (
            (
                "function clearAutopilotTriggeredTimer(",
                "function computeAutopilotViewModel(",
                "function renderAutopilotControls(",
                "async function handleAutopilotToggle(",
            ),
            ("function buildActiveCrewSlotCard(", "function renderOverviewActiveCrews("),
        ),
        "navigation-and-refresh.js": (
            ("function setActiveTab(", "function handleGlobalKeydown("),
            ("let modalWindowsInitialized =",),
        ),
        "draggable-modals.js": (
            ("let modalWindowsInitialized =", "let lastModalWindowInteractAt ="),
            (),
        ),
        "events.js": (
            ("function bindEvents(",),
            ("function applyHqTheme(", "function renderProjectModalDocs("),
        ),
        "theme-and-lightbox.js": (
            (
                "function applyHqTheme(",
                "function openBoardScreenshotLightbox(",
                "function bindThemeTextSizeAndLightboxEvents(",
            ),
            (
                "function bindEvents(",
                "function renderProjectModalDocs(",
                "function isMobileUberViewport(",
            ),
        ),
        "project-docs.js": (
            ("function renderProjectModalDocs(", "function cleanProjectDocMarkdown("),
            ("function applyHqTheme(", "function isMobileUberViewport("),
        ),
        "uber-agent-helpers.js": (
            (
                "const UBER_AGENT_MAX_UPLOAD_BYTES",
                "function isMobileUberViewport(",
                "function buildUberTraceBlock(",
            ),
            ("function cleanProjectDocMarkdown(", "function bindThemeTextSizeAndLightboxEvents("),
        ),
        "activity-timeline.js": (
            ("function renderActivityTimeline(", "function bindTimelineEvents("),
            ("const DS_MOOD_PRESETS", "function applyDesignModeChip("),
        ),
        "design-studio-presets.js": (
            (
                "const DS_MOOD_PRESETS",
                "function getDesignPresetById(",
                "function applyDesignModeChip(",
            ),
            ("function renderActivityTimeline(",),
        ),
        "design-studio-modal.js": (
            ("function openDesignStudioModal(", "async function saveDesignStudioBrand("),
            ("function applySecurityAuditStatus(", "function triggerProjectSecurityAudit("),
        ),
    }

    for filename, (required, forbidden) in ownership_checks.items():
        text = (JS_DIR / filename).read_text(encoding="utf-8")
        for token in required:
            assert token in text, f"Expected {token!r} in {filename}"
        for token in forbidden:
            assert token not in text, f"Stranded {token!r} must not remain in {filename}"

    # Verify relative manifest load ordering for all split chains
    ordered_chains = (
        ("config-state.js", "tooltips.js", "dom-utils.js", "text-formatters.js"),
        ("metrics-report.js", "workspace-dirty-panel.js"),
        ("workspaces.js", "telemetry-kpis.js", "telemetry.js"),
        ("boss-workflow-svg.js", "boss-friction-helpers.js", "report-verdict.js"),
        ("crew-slot-cards.js", "autopilot-controls.js", "boss-active-crews.js"),
        ("navigation-and-refresh.js", "draggable-modals.js"),
        (
            "events.js",
            "theme-and-lightbox.js",
            "project-docs.js",
            "uber-agent-helpers.js",
            "uber-agent-messages.js",
        ),
        ("activity-timeline.js", "design-studio-presets.js", "design-studio-launcher.js"),
    )
    for chain in ordered_chains:
        indices = [JS_BUNDLE_ORDER.index(name) for name in chain]
        assert indices == sorted(indices), f"JS load order broken for chain: {chain}"


def test_css_single_surface_domain_boundaries_and_cascade_order() -> None:
    """Zero compound -and- CSS files remain and every split surface preserves cascade order."""
    disk_css = sorted(p.name for p in CSS_DIR.iterdir() if p.is_file() and p.suffix == ".css")
    compound_css = [name for name in disk_css if "-and-" in name]
    assert not compound_css, f"Compound -and- CSS files must not exist: {compound_css}"

    css_ownership: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
        "tokens.css": ((":root {", 'html[data-theme="light"] {'), (".top-bar {",)),
        "header.css": ((".top-bar {", ".tab-bar {"), (":root {",)),
        "layout.css": ((".dashboard-grid {", ".autopilot-controls {"), (".metrics-grid {",)),
        "metrics.css": ((".metrics-grid {", ".cpu-sparkline-svg {"), (".dashboard-grid {",)),
        "workspaces.css": ((".workspace-card",), ("#telemetry-kpis",)),
        "telemetry.css": (("#telemetry-kpis",), (".workspace-card",)),
        "prose-clamping.css": ((".note-token",), (".workloads-list {",)),
        "workloads.css": ((".workloads-list {",), (".note-token",)),
        "containers.css": (
            ("/* Panel 5: Containers",),
            ("/* Agent Progress Views */", "/* Boss Ticket Overview"),
        ),
        "agent-views.css": (
            ("/* Agent Progress Views */",),
            ("/* Panel 5: Containers", "/* Boss Ticket Overview"),
        ),
        "boss-tickets.css": (
            ("/* Boss Ticket Overview",),
            ("/* Panel 5: Containers", "/* Agent Progress Views */"),
        ),
        "boss-crew-stepper.css": (
            (".nostromo-tooltip {", ".crew-stepper {"),
            (".workflow-graph {", ".crew-friction {"),
        ),
        "workflow-graph.css": ((".workflow-graph {", ".wf-node {"), (".crew-friction {",)),
        "crew-friction.css": (
            (".crew-friction {", ".crew-friction-jump-btn {"),
            (".boss-dialogue-thread {",),
        ),
        "boss-dialogue-thread.css": (
            (".boss-crew-log-box {", ".boss-dialogue-thread {"),
            (".agent-running-strip {",),
        ),
        "agent-running-strip.css": (
            (".agent-subview-bar {", ".agent-running-strip {", ".agent-running-telemetry {"),
            (".artifact-toolbar-row {",),
        ),
        "agent-artifacts.css": (
            (".artifact-toolbar-row {", ".artifact-preview-raw {"),
            (".md-preview {",),
        ),
        "markdown-preview.css": (
            (".md-preview {", ".md-preview .md-table {"),
            (".artifact-toolbar-row {",),
        ),
        "uber-agent-lightbox.css": (
            (".uber-context-pill {", ".uber-lightbox {"),
            (".board-lightbox {",),
        ),
        "screenshot-lightbox.css": (
            (".artifact-screenshots-row {", ".board-lightbox {"),
            (".project-modal-docs-section {",),
        ),
        "project-docs.css": ((".project-modal-docs-section {",), (".workload-view-switch {",)),
        "boss-ticket-timers.css": (
            (".boss-ticket-duration {", ".boss-bump-ticket-btn {"),
            (".workload-view-switch {",),
        ),
        "workloads-resources.css": (
            (".workload-view-switch {", ".overview-workloads-list.is-resources-mode {"),
            (".local-service-row {",),
        ),
        "hardware-thermals.css": (
            (".per-core-grid {", "@media (max-width: 640px)"),
            ("Workspace Project Archive",),
        ),
        "project-archive.css": (
            ("Workspace Project Archive",),
            (".metrics-window-switch {", ".metrics-report-modal {"),
        ),
        "metrics-history-power.css": (
            (".metrics-window-switch {", ".power-profile-block {"),
            (".metrics-report-modal {",),
        ),
        "metrics-report.css": ((".metrics-report-modal {",), (".power-profile-block {",)),
        "draggable-modals.css": (
            ("Draggable, Resizable & Maximizable Modal Windows",),
            ("Interactive Time-Series Charts",),
        ),
        "metrics-charts.css": (
            ("Interactive Time-Series Charts",),
            ("Draggable, Resizable & Maximizable Modal Windows",),
        ),
        "activity-timeline.css": (("Activity Timeline",), (".ds-subview-launcher",)),
        "design-studio-entry.css": (("Entry point 1:",), ("Activity Timeline",)),
        "standalone-agents.css": (
            (".overview-standalone-agents {",),
            (
                ".local-service-row {",
                ".ds-backdrop {",
                ".overview-workloads-list.is-resources-mode",
            ),
        ),
        "local-services.css": (
            (".local-service-row {",),
            (".ds-backdrop {", ".overview-standalone-agents {"),
        ),
        "design-studio-shell.css": (
            (".ds-backdrop {", ".ds-step-bar {"),
            (".local-service-row {",),
        ),
        "design-studio-finalize.css": (("Step 3:", "Step 4:"), (".workspace-dirty-top-row {",)),
        "workspace-dirty.css": (
            (".workspace-dirty-top-row {", ".workspace-dirty-diff {"),
            ("Mobile Layout & >= 34px",),
        ),
        "mobile-touch-targets.css": (("Mobile Layout & >= 34px",), (".workspace-dirty-top-row {",)),
    }

    for filename, (required, forbidden) in css_ownership.items():
        text = (CSS_DIR / filename).read_text(encoding="utf-8")
        assert text.count("{") == text.count("}"), f"Unbalanced braces in {filename}"
        for token in required:
            assert token in text, f"Expected {token!r} in {filename}"
        for token in forbidden:
            assert token not in text, f"Stranded {token!r} must not remain in {filename}"

    # Verify critical cascade order invariants across CSS_BUNDLE_ORDER
    cascade_chains = (
        ("tokens.css", "header.css", "layout.css", "metrics.css"),
        ("workspaces.css", "telemetry.css", "prose-clamping.css", "workloads.css"),
        ("containers.css", "agent-views.css", "boss-tickets.css"),
        (
            "boss-crew-stepper.css",
            "workflow-graph.css",
            "crew-friction.css",
            "boss-dialogue-thread.css",
            "agent-running-strip.css",
            "agent-artifacts.css",
            "markdown-preview.css",
        ),
        (
            "uber-agent-drawer.css",
            "uber-agent-lightbox.css",
            "screenshot-lightbox.css",
            "project-docs.css",
            "boss-ticket-timers.css",
            "workloads-resources.css",
        ),
        ("workloads.css", "workloads-resources.css"),
        (
            "hardware-thermals.css",
            "project-archive.css",
            "metrics-history-power.css",
            "metrics-report.css",
        ),
        ("draggable-modals.css", "metrics-charts.css"),
        ("activity-timeline.css", "design-studio-entry.css"),
        (
            "standalone-agents.css",
            "local-services.css",
            "design-studio-shell.css",
            "design-studio-stages.css",
            "design-studio-finalize.css",
        ),
        ("design-studio-finalize.css", "workspace-dirty.css", "mobile-touch-targets.css"),
    )
    for chain in cascade_chains:
        indices = [CSS_BUNDLE_ORDER.index(name) for name in chain]
        assert indices == sorted(indices), f"CSS cascade order broken for chain: {chain}"


def test_assembled_bundles_are_non_empty_and_balanced() -> None:
    """Assembled JS and CSS bundles build cleanly with balanced CSS braces and IIFE framing."""
    clear_static_asset_cache()
    js_bundle = get_bundled_js(STATIC_DIR)
    css_bundle = get_bundled_css(STATIC_DIR)
    assert js_bundle is not None
    assert css_bundle is not None

    js_text = js_bundle[0].decode("utf-8")
    css_text = css_bundle[0].decode("utf-8")
    assert js_text.startswith('(() => {\n  "use strict";\n\n')
    assert js_text.endswith("})();\n")
    assert css_text.count("{") == css_text.count("}")
    assert len(js_bundle[1]) == 8
    assert len(css_bundle[1]) == 8
