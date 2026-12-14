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
