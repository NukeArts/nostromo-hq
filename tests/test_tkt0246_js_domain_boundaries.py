"""TKT-0246: residual misaligned JS domain slices live in focused modules."""

from __future__ import annotations

from pathlib import Path

from nostromo_hq.static_assets import JS_BUNDLE_ORDER, read_bundled_js

STATIC_DIR = Path(__file__).resolve().parent.parent / "src" / "nostromo_hq" / "static"
JS_DIR = STATIC_DIR / "js"

_REHOMED_MODULES: dict[str, tuple[str, ...]] = {
    "boss-crew-helpers.js": (
        "function ticketStatusVariant(",
        "const CREW_SOURCE_LABELS =",
        "function formatCrewSourceLabel(",
        "function normalizeTicketKey(",
    ),
    "workloads-buffer.js": (
        "function truncateWorkloadTooltip(",
        "function buildWorkloadIdentityKey(",
    ),
    "containers.js": (
        "function truncateContainerTooltip(",
        "function normalizeContainersSnapshot(",
        "function createContainerRow(",
        "function renderContainers(",
    ),
    "local-services.js": (
        "function renderLocalServices(",
        "async function fetchLocalServices(",
    ),
    "markdown-parser.js": (
        "const MAX_MD_BLOCK_DEPTH =",
        "function normalizeMarkdownInput(",
        "function measureMarkdownIndent(",
        "function parseMarkdownListItem(",
    ),
    "agent-elapsed.js": (
        "function agentStatusBadgeMeta(",
        "const AGENT_REPORT_LABELS =",
        "function formatAgentLiveContext(",
        "function formatElapsedFromIso(",
    ),
    "activity-timeline-helpers.js": (
        "const TIMELINE_MIN_ZOOM =",
        "const TIMELINE_ROLE_LABELS =",
        "function getTimelineRailWidthPx(",
        "function formatTimelineDuration(",
    ),
    "formatters-and-footer.js": (
        "function summarizeBoardFiles(",
        "function formatBytes(",
        "function formatPercent(",
        "function formatDuration(",
        "function formatUptime(",
        "function renderFooter(",
        "function formatTimestamp(",
        "function progressLevel(",
        "function cpuProgressLevel(",
    ),
    "project-modal-states.js": (
        "function isSafeHttpUrl(",
        "function isSafeProjectDownloadUrl(",
        "function formatProjectCrewStage(",
        "function renderProjectModalLoading(",
        "function renderProjectModalError(",
    ),
}

_REMOVED_FROM_OLD_HOSTS: dict[str, tuple[str, ...]] = {
    "agents.js": ("function ticketStatusVariant(", "const CREW_SOURCE_LABELS ="),
    "telemetry.js": ("function truncateWorkloadTooltip(", "function buildWorkloadIdentityKey("),
    "workloads.js": ("function normalizeContainersSnapshot(", "function renderLocalServices("),
    "containers.js": (
        "function agentStatusBadgeMeta(",
        "const MAX_MD_BLOCK_DEPTH =",
        "function measureMarkdownIndent(",
    ),
    "markdown.js": ("function formatElapsedFromIso(", "function findCrewRunInStateForActiveCrew("),
    "uber-agent-drawer.js": (
        "const TIMELINE_MIN_ZOOM =",
        "function getTimelineRailWidthPx(",
        "function formatTimelineDuration(",
    ),
    "dialogue-parser.js": (
        "function summarizeBoardFiles(",
        "function formatBytes(",
        "function renderFooter(",
    ),
    "workspace-dirty-panel.js": (
        "function isSafeHttpUrl(",
        "function renderProjectModalLoading(",
        "function renderProjectModalError(",
    ),
}


def test_rehomed_js_domain_modules_own_expected_symbols_and_fit_line_budget() -> None:
    """Every re-homed JS module exists in JS_BUNDLE_ORDER, stays <= 800 lines, and owns its API."""
    for name, needles in _REHOMED_MODULES.items():
        assert name in JS_BUNDLE_ORDER, f"{name} missing from JS_BUNDLE_ORDER"
        path = JS_DIR / name
        assert path.is_file(), f"{name} missing on disk"
        text = path.read_text(encoding="utf-8")
        lines = len(text.splitlines())
        assert lines <= 800, f"{name} exceeded 800-line ceiling ({lines} lines)"
        for needle in needles:
            assert needle in text, f"{needle} missing from {name}"


def test_stranded_js_slices_removed_from_former_host_modules() -> None:
    """Former host modules no longer contain stranded code from unrelated domains."""
    for name, forbidden in _REMOVED_FROM_OLD_HOSTS.items():
        text = (JS_DIR / name).read_text(encoding="utf-8")
        for needle in forbidden:
            assert needle not in text, f"Stranded symbol {needle!r} still present in {name}"


def test_rehomed_js_bundle_order_invariants() -> None:
    """Re-homed modules preserve exact runtime adjacency in JS_BUNDLE_ORDER."""
    idx = JS_BUNDLE_ORDER.index
    assert idx("dialogue-parser.js") + 1 == idx("formatters-and-footer.js")
    assert idx("project-modal.js") + 1 == idx("project-modal-states.js")
    assert idx("telemetry.js") + 1 == idx("workloads-buffer.js")
    assert idx("workloads-buffer.js") + 1 == idx("workloads.js")
    assert idx("workloads.js") + 1 == idx("containers.js")
    assert idx("containers.js") + 1 == idx("local-services.js")
    assert idx("markdown-parser.js") + 1 == idx("markdown.js")
    assert idx("agent-elapsed.js") + 1 == idx("agent-running-strip.js")
    assert idx("agents.js") + 1 == idx("boss-crew-helpers.js")
    assert idx("activity-timeline-helpers.js") + 1 == idx("activity-timeline.js")


def test_assembled_bundle_preserves_all_rehomed_symbols() -> None:
    """The assembled /static/app.js bundle retains every re-homed symbol."""
    bundle = read_bundled_js(STATIC_DIR)
    for needles in _REHOMED_MODULES.values():
        for needle in needles:
            assert needle in bundle, f"Re-homed symbol {needle!r} missing from assembled app.js"
