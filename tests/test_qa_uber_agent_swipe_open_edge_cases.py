"""QA GÖDEL Check adversarial regression tests for TKT-0141 (Mobile Swipe-Left Uber Drawer)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests._static_bundle import read_app_js_bytes

_HARNESS_PATH = Path(__file__).resolve().parent / "_qa_uber_swipe_open_godel_harness.js"


def _find_node_binary() -> str | None:
    """Locate a local Node.js runtime (system or playwright bundled driver)."""
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in sorted(
            cache_root.glob("archive-v0/*/lib/python*/site-packages/playwright/driver/node")
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def _run_godel_probe(tmp_path: Path, scenario: str) -> dict[str, object]:
    """Run an isolated Node VM probe with a per-test app.js bundle (no shared /tmp races)."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not found")
    app_js = tmp_path / "app.js"
    app_js.write_bytes(read_app_js_bytes())
    proc = subprocess.run(
        [node_bin, str(_HARNESS_PATH), str(app_js), scenario],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    return json.loads(proc.stdout.strip())


def test_godel_overlays_mid_drag_and_non_hidden_visibility_states(tmp_path: Path) -> None:
    """GÖDEL Probe 1: Remaining unflagged overlays, visibility states & mid-drag interruptions."""
    res = _run_godel_probe(tmp_path, "godel_overlays_mid_drag_and_visibility")
    for key in (
        "blocked_overnight-window-popover",
        "blocked_metrics-report-backdrop",
        "blocked_archived-projects-backdrop",
        "blocked_sec-audit-backdrop",
        "blocked_ref-audit-backdrop",
        "blockedDynamicDialog",
    ):
        assert res[key] is True, f"Expected swipe-left blocked for {key}"

    assert res["openedWhenDialogDisplayNone"] is True
    assert res["openedWhenDialogVisibilityHidden"] is True
    assert res["openedWhenDialogHiddenProp"] is True

    assert res["draggingBeforeOverlayMove"] is True
    assert res["cleanAfterMidDragOverlayOnMove"] is True
    assert res["stillCleanAfterEnd"] is True

    assert res["draggingBeforeOverlayEnd"] is True
    assert res["cleanAfterMidDragOverlayOnEnd"] is True
    assert res["stayedOpenAfterMidDragToggleAndCancel"] is True


def test_godel_viewport_boundaries_malformed_events_and_non_overflow_targets(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2: Exact 960/961 boundary, throwing matchMedia, flick, lockout & edge targets."""
    res = _run_godel_probe(tmp_path, "godel_boundaries_malformed_and_non_overflow")
    assert res["blockedAt961Fine"] is True
    assert res["blockedAt961MatchMediaThrows"] is True
    assert res["blockedAtNaNWidthFine"] is True
    assert res["openedAt960Fine"] is True
    assert res["openedSingleFrameFlick"] is True
    assert res["blockedAfterRightwardLockout"] is True
    assert res["openedOnShortCode"] is True
    assert res["openedOnContentEditableFalse"] is True
    assert res["openedOnNonChartIconSvg"] is True
    assert res["blockedOnSparklineSvgTextNode"] is True
    assert res["blockedOnDataPanZoom"] is True
    assert res["malformedEventsNoThrow"] is True


def test_godel_coexistence_with_boss_swipe_right_and_scroll_integrity(tmp_path: Path) -> None:
    """GÖDEL Probe 3: Boss swipe-right coexistence, open-drawer no-op & zero scroll/history leak."""
    res = _run_godel_probe(tmp_path, "godel_coexistence_and_scroll_integrity")
    assert res["cancelledDragZeroScrollTo"] is True
    assert res["cancelledDragZeroHistory"] is True
    assert res["bossSwipeRightDoesNotTouchUber"] is True
    assert res["bossSwipeLeftOpensUber"] is True
    assert res["swipeLeftInsideOpenDrawerNoOp"] is True


def test_godel_async_popstate_and_tab_navigation_history_hygiene(tmp_path: Path) -> None:
    """GÖDEL Probe 4: Async browser popstate cycles and tab-navigation replaceState hygiene."""
    res = _run_godel_probe(tmp_path, "godel_async_popstate_and_tab_nav_cycles")
    assert res["cycleAOpen1"] is True
    assert res["cycleAClosed1"] is True
    assert res["cycleAHistIdxAfterAsyncBack"] == 0
    assert res["cycleAOpen2"] is True
    assert res["cycleAClosedByBack"] is True
    assert res["cycleAHistIdxFinal"] == 0

    assert res["cycleBClosedAfterTabNav"] is True
    assert res["cycleBCleanedDrawerFlagOnReplace"] is True
    assert res["cycleBReopened"] is True
    assert res["cycleBDrawerStateCount"] == 1
    assert res["cycleBClosedByBack"] is True

    # Cycle C async-race invariant: rapid re-open before delayed popstate must stay open
    # and remain cleanly dismissible by the next real Android Back press, returning to
    # Cycle C's starting history index (1, preserving Cycle B's #boss tab navigation).
    assert res["cycleCStartHistoryIndex"] == 1
    assert res["cycleCOpenBeforeDelayedPopstate"] is True
    assert res["cycleCOpenAfterDelayedPopstate"] is True
    assert res["cycleCClosedBySubsequentBack"] is True
    assert res["cycleCFinalHistoryIndex"] == res["cycleCStartHistoryIndex"]
    assert res["cycleCFinalStateHasDrawerFlag"] is False
