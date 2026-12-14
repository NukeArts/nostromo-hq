"""Structural regression tests for the TKT-0204 frontend god-function refactors."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

JS_DIR = Path(__file__).resolve().parents[1] / "src/nostromo_hq/static/js"
JS = JS_DIR / "project-modal.js"

HELPERS = (
    "renderProjectModalServiceAndLinks",
    "renderProjectModalGitSummary",
    "renderProjectModalTicketCounts",
    "renderProjectModalCrewStrip",
    "renderProjectModalDownloads",
    "renderProjectModalArchiveControls",
    "renderProjectArchiveIdle",
    "renderProjectArchiveConfirm",
    "submitProjectArchive",
)


def _function_length(src: str, name: str) -> int:
    match = re.search(rf"^  (?:async )?function {name}\(", src, re.M)
    assert match, name
    end = re.search(r"^  }$", src[match.start() :], re.M)
    assert end
    return src[match.start() : match.start() + end.end()].count("\n") + 1


def test_helpers_exist_and_main_renderer_is_slim() -> None:
    src = JS.read_text(encoding="utf-8")
    for name in HELPERS:
        assert re.search(rf"function {name}\(", src), name
    assert _function_length(src, "renderProjectModalData") <= 80
    assert "renderProjectModalDownloads(overview);" in src
    assert "renderProjectModalArchiveControls(overview);" in src


def test_archive_endpoint_preserved() -> None:
    src = JS.read_text(encoding="utf-8")
    assert "/api/projects/${encodeURIComponent(projectName)}/archive" in src


@pytest.mark.parametrize(
    ("filename", "entry_fn", "max_lines", "helpers"),
    [
        (
            "boss-workflow-graph.js",
            "deriveBossWorkflowGraph",
            150,
            (
                "bucketWorkflowContextEntries",
                "mergeLiveRunStageHistory",
                "computeWorkflowNodeStatuses",
                "computeWorkflowBounceEdges",
            ),
        ),
        (
            "metrics-report.js",
            "renderMetrics",
            80,
            (
                "buildCpuMetricCard",
                "buildMemoryMetricCard",
                "buildThermalMetricCard",
                "buildDiskMetricCard",
                "buildHostMetaStrip",
            ),
        ),
        (
            "boss-ticket-detail.js",
            "renderBossTicketDetail",
            40,
            (
                "renderBossTicketHeaderActions",
                "renderBossTicketDescription",
                "renderBossTicketDialogueSection",
            ),
        ),
        (
            "event-bindings.js",
            "bindEvents",
            40,
            ("bindBossFilterEvents", "bindModalCloseEvents"),
        ),
        (
            "uber-agent-drawer.js",
            "bindUberAgentEvents",
            80,
            ("bindUberPopstateAndSwipeEvents",),
        ),
        (
            "uber-agent-swipe-open.js",
            "bindUberAgentSwipeOpenGesture",
            50,
            (
                "readSingleTouchPoint",
                "resetUberSwipePreview",
                "handleUberSwipeOpenTouchStart",
                "handleUberSwipeOpenTouchMove",
                "handleUberSwipeOpenTouchEnd",
            ),
        ),
        (
            "telemetry-kpis.js",
            "resolveOverviewTelemetryMetrics",
            75,
            (
                "computePassRatePercent",
                "computeFallbackTelemetryMetrics",
            ),
        ),
        (
            "markdown.js",
            "renderInlineMarkdown",
            60,
            (
                "consumeInlineCodeSpan",
                "consumeInlineMarkdownLink",
                "consumeInlineEmphasis",
            ),
        ),
        (
            "ticket-estimator.js",
            "renderBossEffortAdvisor",
            60,
            (
                "buildAdvisorMetricsRow",
                "buildAdvisorOvernightActions",
            ),
        ),
        (
            "project-modal.js",
            "renderArchivedProjectsList",
            25,
            (
                "restoreArchivedProject",
                "permanentlyDeleteArchivedProject",
                "buildArchivedProjectCard",
            ),
        ),
    ],
)
def test_refactored_frontend_coordinators_and_helpers(
    filename: str,
    entry_fn: str,
    max_lines: int,
    helpers: tuple[str, ...],
) -> None:
    src = (JS_DIR / filename).read_text(encoding="utf-8")
    for helper in helpers:
        assert re.search(rf"^  (?:async )?function {helper}\(", src, re.M), f"{filename}:{helper}"
    assert _function_length(src, entry_fn) <= max_lines


def test_tkt0301_extracted_helpers_stay_compact_and_modular() -> None:
    """Verify TKT-0301 touch handlers stay <= 50 lines and files stay within modularity budget."""
    swipe_src = (JS_DIR / "uber-agent-swipe-open.js").read_text(encoding="utf-8")
    for fn_name in (
        "readSingleTouchPoint",
        "resetUberSwipePreview",
        "handleUberSwipeOpenTouchStart",
        "handleUberSwipeOpenTouchMove",
        "handleUberSwipeOpenTouchEnd",
    ):
        assert _function_length(swipe_src, fn_name) <= 50, fn_name

    for filename in (
        "uber-agent-swipe-open.js",
        "telemetry-kpis.js",
        "markdown.js",
        "ticket-estimator.js",
        "project-modal.js",
    ):
        line_count = len((JS_DIR / filename).read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"{filename} exceeded 800 lines ({line_count})"
