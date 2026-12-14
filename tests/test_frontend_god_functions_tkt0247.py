"""Structural and syntax regression tests for TKT-0247 frontend god-function refactors."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests._static_bundle import materialized_app_js_path
from tests._test_helpers import find_node_binary

JS_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static" / "js"

REFACTORED_MODULES: list[tuple[str, str, int, tuple[str, ...]]] = [
    (
        "audit-modal-shared.js",
        "createAuditModalController",
        130,
        (
            "_buildFindingCardActions",
            "_buildFindingCardMeta",
            "_renderFindingCard",
            "_applyAuditStatus",
            "_triggerAuditRun",
            "_dispatchAuditFix",
            "_syncAuditScopeControls",
            "_renderAuditSeverityFilters",
            "_renderAuditModalBody",
            "_openAuditReportModal",
            "_bindAuditModalEvents",
        ),
    ),
    (
        "audit-loop-shared.js",
        "createAuditLoopController",
        160,
        (
            "formatPhaseBadge",
            "formatTrend",
            "_syncAuditLoopControls",
            "_syncAuditLoopToggleButton",
            "_renderAuditLoopSubrow",
            "_renderAuditLoopContainer",
            "_applyAuditLoopData",
            "_toggleAuditLoop",
            "_bindAuditLoopEvents",
        ),
    ),
    (
        "agent-view/artifacts.js",
        "renderAgentArtifactsPanel",
        90,
        (
            "buildArtifactHeaderBar",
            "buildArtifactSelectorBar",
            "buildArtifactScreenshotsDisclosure",
            "buildArtifactPreviewBody",
        ),
    ),
    (
        "agent-view/history.js",
        "renderAgentActivityAndHistory",
        120,
        (
            "buildAgentActivityHeader",
            "formatAgentWorkloadsIdleMessage",
            "syncAgentWorkloadsSection",
            "buildAgentHistoryTable",
            "restoreAgentViewScrollPositions",
        ),
    ),
    (
        "agent-view/scaffold.js",
        "ensureAgentViewScaffold",
        80,
        (
            "buildAgentSubviewBar",
            "buildAgentWorkloadScaffold",
            "_bindAgentSubviewSwitcher",
        ),
    ),
    (
        "agent-view.js",
        "renderAgentSummaryPanel",
        60,
        (
            "buildAgentSummaryStatusBadges",
            "buildAgentSummaryMetrics",
            "buildAgentLatestActivityBox",
        ),
    ),
    (
        "draggable-modals.js",
        "initDraggableResizableModals",
        90,
        (
            "attachModalDragBehavior",
            "attachModalResizeBehavior",
            "_computeResizedModalRect",
        ),
    ),
    (
        "audit-loops-meta-svg.js",
        "buildAuditLoopMetaSvg",
        90,
        (
            "indexRoundHistory",
            "buildConvergenceRoundCard",
            "buildActiveLoopFooter",
        ),
    ),
    (
        "cpu-sparkline.js",
        "buildMetricsReportChartsSection",
        70,
        (
            "buildMetricsReportChartCard",
            "_computeMetricsChartYBounds",
            "_appendMetricsChartAxesAndRef",
            "_appendMetricsChartSeries",
        ),
    ),
    (
        "activity-timeline.js",
        "renderActivityTimeline",
        125,
        (
            "renderTimelineAxisTicks",
            "_renderTimelineSystemRow",
            "renderTimelineLaneRow",
            "_bindTimelineScrollerEvents",
        ),
    ),
    (
        "activity-timeline.js",
        "bindTimelineEvents",
        65,
        ("_bindTimelineScrollerEvents",),
    ),
    (
        "design-studio-events.js",
        "bindDesignStudioEvents",
        25,
        (
            "_applyDesignStudioDefaultTheme",
            "_bindDesignStudioModalChromeEvents",
            "_bindDesignStudioInspirationEvents",
            "_bindDesignStudioChatAndBrandEvents",
        ),
    ),
    (
        "boss-tickets.js",
        "renderBossTicketList",
        115,
        (
            "_renderBossTicketsStatusBar",
            "buildBossTicketCard",
            "_renderBossTicketListDisclosure",
        ),
    ),
    (
        "boss-crew-friction.js",
        "renderBossCrewFriction",
        95,
        (
            "_attachBossFrictionClampToggle",
            "_resolveBossFrictionDisplay",
            "_renderBossFrictionFailureCta",
            "_renderBossFixLoopSpotlightBanner",
        ),
    ),
    (
        "boss-workflow-svg.js",
        "renderBossWorkflowGraph",
        120,
        (
            "_buildWorkflowGraphNodeEl",
            "_attachWorkflowNodeDuration",
            "_buildWorkflowCycleFrame",
            "_buildWorkflowBounceLane",
        ),
    ),
    (
        "workspaces.js",
        "renderWorkspaces",
        65,
        (
            "_buildWorkspaceDirtyControls",
            "_buildWorkspaceBoardRow",
            "buildWorkspaceCard",
        ),
    ),
    (
        "boss-crew-controls.js",
        "renderBossCrewControls",
        60,
        (
            "_resetBossCrewControlsEmpty",
            "_renderBossCrewLaunchingState",
            "_renderBossCrewPrimaryState",
            "_renderBossCrewLogPanel",
        ),
    ),
]


def _function_body(src: str, name: str) -> str:
    match = re.search(rf"^  (?:async )?function {name}\(", src, re.M)
    assert match, f"Missing top-level function {name}"
    end = re.search(r"^  }$", src[match.start() :], re.M)
    assert end, f"Unclosed function {name}"
    return src[match.start() : match.start() + end.end()]


@pytest.mark.parametrize(
    ("rel_path", "entry_fn", "max_lines", "helpers"),
    REFACTORED_MODULES,
)
def test_refactored_module_coordinators_and_helpers(
    rel_path: str,
    entry_fn: str,
    max_lines: int,
    helpers: tuple[str, ...],
) -> None:
    path = JS_DIR / rel_path
    src = path.read_text(encoding="utf-8")
    assert src.count("\n") <= 800, f"{rel_path} exceeds 800 lines"
    for helper in helpers:
        assert re.search(rf"^  (?:async )?function {helper}\(", src, re.M), (
            f"{rel_path}: missing module-level helper {helper}"
        )
    fn_lines = _function_body(src, entry_fn).count("\n") + 1
    assert fn_lines <= max_lines, f"{rel_path}:{entry_fn} has {fn_lines} lines (> {max_lines})"


def _max_control_depth(body: str) -> int:
    """Estimate maximum nested control-flow block depth inside a JS function body."""
    depth = 0
    max_depth = 0
    control_re = re.compile(r"^\s*(?:if|else\s+if|for|while|switch|try)\b.*\{\s*$")
    stack: list[bool] = []
    for line in body.splitlines()[1:-1]:
        stripped = line.strip()
        if not stripped or stripped.startswith("//"):
            continue
        opens = stripped.count("{")
        closes = stripped.count("}")
        is_ctrl = bool(control_re.match(line))
        if closes and stack:
            for _ in range(min(closes, len(stack))):
                if stack.pop():
                    depth -= 1
        for idx in range(opens):
            mark = is_ctrl and idx == 0
            stack.append(mark)
            if mark:
                depth += 1
                max_depth = max(max_depth, depth)
    return max_depth


def test_audit_loop_meta_svg_flattened_nesting() -> None:
    src = (JS_DIR / "audit-loops-meta-svg.js").read_text(encoding="utf-8")
    for fn_name in (
        "indexRoundHistory",
        "buildConvergenceRoundCard",
        "buildActiveLoopFooter",
        "buildAuditLoopMetaSvg",
    ):
        body = _function_body(src, fn_name)
        ctrl_depth = _max_control_depth(body)
        assert ctrl_depth <= 3, f"{fn_name} control depth {ctrl_depth} exceeds 3"


def test_assembled_app_js_passes_node_syntax_check() -> None:
    node_bin = find_node_binary()
    assert node_bin is not None, "Node.js binary is required for syntax validation"
    app_js = materialized_app_js_path()
    proc = subprocess.run(
        [node_bin, "--check", str(app_js)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"node --check failed: {proc.stderr}"
